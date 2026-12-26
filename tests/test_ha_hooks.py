"""Groundwork for several servers on one database (1.8.0, #196): usage and GPU-hour rows are added to in the database, so
two writers lose nothing; the extension hooks that decide which server runs the leader-only work, add a lock across
servers to every placement, and replace marking every machine offline at the start; and without an extension, nothing
changes (FY-HA-*).

Two writers are two threads with their own sessions (two servers on one database look the same to it). Each test that
races them holds both at their first write to the row, so the old way (load the row, add, write the total back) would
lose one side's counts every time, not now and then."""

import asyncio
import contextlib
import threading
from datetime import timedelta

import pytest
from sqlalchemy import event, func, insert, select

from forgeyard.training import dispatch as training_dispatch
from forgeyard import extensions
from forgeyard.backup import runs as backup_runs
from forgeyard.db import GpuUsageDaily, Node, Replica, UsageDaily, Workload, get_engine, new_session, utcnow
from forgeyard.gateway import batches, batchfiles, requestlog, videojobs
from forgeyard.gateway.usage import Recorder, recorder
from forgeyard.machines import liveness
from forgeyard.models import trials
from forgeyard.notify import events as notify_events, outbox
from forgeyard.workloads import autoscale, gpu_hours, offline, placement, sleep
from tests.conftest import PG_URL
from tests.test_gpu_hours import chat, clock, gpu_ms  # noqa: F401 (the fixtures)
from tests.test_scheduler import deploy, fleet  # noqa: F401 (the fixture)
from tests.waits import until, wait_until
from tests.workload_helpers import make_node

DAY0 = 1_762_732_800.0   # 2025-11-10 00:00 UTC
WRITER = "ha-writer-"


def record(rec: Recorder, n: int, latency_ms: int = 40, username: str = "owner") -> None:
    for _ in range(n):
        rec.record(source="api", key_id=1, user_id=1, username=username, model="chat", deployment_id=5, status=200,
                   latency_ms=latency_ms, prompt_tokens=10, completion_tokens=5)


def usage_rows() -> list[UsageDaily]:
    db = new_session()
    try:
        return list(db.scalars(select(UsageDaily).where(UsageDaily.model == "chat")).all())
    finally:
        db.close()


@contextlib.contextmanager
def held_at_first(statement_prefix: str, writers: int = 2):
    """Hold each thread at its first statement starting with `statement_prefix` until every writer has reached its own:
    both have read whatever they read before writing."""
    barrier = threading.Barrier(writers, timeout=10)   # timing: a writer that never comes fails the test, not hangs it
    seen = threading.local()

    def before(conn, cursor, statement, params, context, executemany):
        if not threading.current_thread().name.startswith(WRITER):
            return   # the app's own usage writer, say
        if statement.lstrip().upper().startswith(statement_prefix) and not getattr(seen, "done", False):
            seen.done = True
            barrier.wait()

    engine = get_engine()
    event.listen(engine, "before_cursor_execute", before)
    try:
        yield
    finally:
        event.remove(engine, "before_cursor_execute", before)


def race(*fns) -> None:
    errors: list[BaseException] = []

    def run(fn):
        try:
            fn()
        except BaseException as e:   # reported below, in the test's thread
            errors.append(e)

    threads = [threading.Thread(target=run, args=(fn,), name=f"{WRITER}{i}") for i, fn in enumerate(fns)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(30)   # timing: both flushes take milliseconds; 30 s only bounds a hang
    assert not errors, errors
    assert not any(t.is_alive() for t in threads)


# ------------------------------------------------------------------ counts added in the database
def test_fy_ha_001_two_writers_flushing_one_usage_row_both_count(client):
    """FY-HA-001: two recorders (two servers) flush the same (day, key, model, deployment) row at the same moment: the
    row holds the requests, tokens and latency histogram of both, and stays one row."""
    rec_a, rec_b = Recorder(clock=lambda: DAY0), Recorder(clock=lambda: DAY0)
    record(rec_a, 1)
    rec_a.flush()                                   # the row exists: both writers find it
    record(rec_a, 3, latency_ms=40)
    record(rec_b, 5, latency_ms=700)
    with held_at_first("UPDATE USAGE_DAILY"):
        race(rec_a.flush, rec_b.flush)
    rows = usage_rows()
    assert len(rows) == 1
    row = rows[0]
    assert row.requests == 9 and row.prompt_tokens == 90 and row.completion_tokens == 45
    assert sum(row.latency_buckets) == 9 and row.latency_ms_sum == 4 * 40 + 5 * 700


def test_fy_ha_002_a_row_another_writer_inserted_first_gets_the_counts_added(client):
    """FY-HA-002: when the row appears after this writer found none (another server inserted it first), the row's
    unique key refuses the second insert and this writer's counts are added to that row: nothing lost, no error, one
    row."""
    rec = Recorder(clock=lambda: DAY0)
    record(rec, 2, latency_ms=40)
    other = {"requests": 7, "errors": 0, "limited": 0, "prompt_tokens": 70, "completion_tokens": 35,
             "latency_ms_sum": 7 * 700, "latency_buckets": [0] * 4 + [7] + [0] * 20}
    inserted = []

    def after(conn, cursor, statement, params, context, executemany):
        if statement.lstrip().upper().startswith("UPDATE USAGE_DAILY") and cursor.rowcount == 0 and not inserted:
            inserted.append(1)   # the other server's insert, between this writer's UPDATE and its INSERT
            conn.execute(insert(UsageDaily).values(day="2025-11-10", source="api", key_id=1, user_id=1,
                                                   username="owner", model="chat", target="local", deployment_id=5,
                                                   **other))

    engine = get_engine()
    event.listen(engine, "after_cursor_execute", after)
    try:
        rec.flush()
    finally:
        event.remove(engine, "after_cursor_execute", after)
    assert inserted
    rows = usage_rows()
    assert len(rows) == 1
    assert rows[0].requests == 9 and rows[0].prompt_tokens == 90 and rows[0].latency_ms_sum == 2 * 40 + 7 * 700
    assert sum(rows[0].latency_buckets) == 9


def test_fy_ha_003_two_writers_flushing_one_gpu_hours_row_both_count(chat):  # noqa: F811
    """FY-HA-003: two meters (two servers) write GPU time of the same replica, day and card at the same moment: the row
    holds both writes (10 s each here), and stays one row."""
    other = gpu_hours.Meter(clock=lambda: chat.clock.t[0], busy=lambda uid: 0.0)
    chat.clock.t[0] += 5
    recorder.flush()                                # the row exists: both writers find it
    db = new_session()
    try:
        other.sample(db)                            # the second meter counts from here, as at a server's start
    finally:
        db.close()
    before = gpu_ms()
    assert before == 5_000
    chat.clock.t[0] += 10

    def write(meter):
        def run():
            db = new_session()
            try:
                meter.collect(db)
                db.commit()
                meter.committed()
            finally:
                db.close()
        return run

    with held_at_first("UPDATE GPU_USAGE_DAILY"):
        race(write(recorder.gpu), write(other))
    assert gpu_ms() - before == 2 * 10_000
    db = new_session()
    try:
        assert db.scalar(select(func.count()).select_from(GpuUsageDaily)) == 1
    finally:
        db.close()


# ------------------------------------------------------------------ the placement lock
def recording_lock(entered: list):
    """A placement lock hook that records the session it is entered with and whether the process-wide lock is held."""
    @contextlib.contextmanager
    def lock(db):
        entered.append((db, placement._lock.locked()))
        yield
    return lock


def test_fy_ha_004_a_placement_lock_hook_holds_every_placement(fleet):  # noqa: F811
    """FY-HA-004: an extension's placement lock is entered by a placement pass with that pass's session, inside the
    process-wide lock, and by a placement through the API (a deploy); the replica is placed as without it."""
    c, a100, rtx = fleet
    entered: list = []
    extensions.registry.placement_lock(recording_lock(entered))
    db = new_session()
    try:
        placement.place_pending(db)
        assert entered and entered[-1] == (db, True)
    finally:
        db.close()
    entered.clear()
    dep = deploy(c, "chat", "qwen3-4b", "vllm")
    assert entered and all(inside for _, inside in entered)
    reps = c.get(f"/api/deployments/{dep['deployment']['id']}").json()["deployment"]["workload"]["replica_list"]
    assert reps[0]["machine"] is not None


def test_fy_ha_005_a_placement_lock_that_fails_stops_the_placement(fleet):  # noqa: F811
    """FY-HA-005: a placement lock hook that raises stops the placement (fails closed): placing without the lock across
    servers could give one card to two replicas. The replica waits; the next pass with a working lock places it."""
    c, a100, rtx = fleet
    broken = {"on": True}

    def lock(db):
        if broken["on"]:
            raise RuntimeError("lock unavailable")
        return contextlib.nullcontext()

    deploy(c, "chat", "qwen3-4b", "vllm")       # placed before the hook: then stopped and started again below
    db = new_session()
    try:
        w = db.scalar(select(Workload).where(Workload.name == "chat"))
        r = db.scalar(select(Replica).where(Replica.workload_id == w.id, Replica.final.is_(False)))
        r.node_id, r.gpus = None, []
        db.commit()
        extensions.registry.placement_lock(lock)
        with pytest.raises(RuntimeError):
            placement.place_pending(db)
        db.rollback()
        assert not placement._lock.locked()
        assert db.scalar(select(Replica.node_id).where(Replica.id == r.id)) is None
        broken["on"] = False
        placement.place_pending(db)
        assert db.scalar(select(Replica.node_id).where(Replica.id == r.id)) is not None
    finally:
        db.close()


# ------------------------------------------------------------------ the leader hook
def test_fy_ha_006_the_leader_hook_default_and_answers(client):
    """FY-HA-006: without a hook every server leads every piece of work; with hooks, only when every one says so; a
    hook that raises counts as not leading (the work is skipped here, never done twice)."""
    reg = extensions.registry
    assert all(reg.is_leader(name) for name in extensions.LEADER_WORK)
    asked = []
    reg.leader(lambda name: asked.append(name) or name != "backups")
    assert reg.is_leader("trials") and not reg.is_leader("backups") and asked == ["trials", "backups"]
    reg.leader(lambda name: 1 / 0)
    assert not reg.is_leader("trials")


async def _ticks(loop, name: str, asked: list, work: list, leading: bool) -> None:
    """Run `loop` (a coroutine) as a task until the leader hook was asked for `name` three times (not leading) or the
    work ran (leading)."""
    task = asyncio.create_task(loop)
    try:
        if leading:
            await until(lambda: work, f"{name}: the work ran", timeout=5)   # timing: ticks every 10 ms here
        else:
            await until(lambda: asked.count(name) >= 3, f"{name}: three ticks", timeout=5)   # timing: as above
    finally:
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task


def _loops(monkeypatch, work: list) -> dict:
    """Each leader-only loop, its interval at 10 ms and its work replaced by a recorder."""
    def did(*a, **k):
        work.append(1)
        return 0

    async def did_async(*a, **k):
        work.append(1)

    monkeypatch.setattr(offline, "move_off", did)
    monkeypatch.setattr(trials, "running_ids", lambda: did() or [])
    monkeypatch.setattr(trials.runner, "enabled", True)
    monkeypatch.setattr(batches, "TICK_SECONDS", 0.01)
    monkeypatch.setattr(batches.Dispatcher, "round", did_async)
    monkeypatch.setattr(videojobs, "sweep", did_async)
    monkeypatch.setattr(notify_events, "TICK_SECONDS", 0.01)
    monkeypatch.setattr(notify_events, "evaluate", did)
    monkeypatch.setattr(backup_runs, "tick", did)
    for mod in (requestlog, batchfiles, outbox):
        monkeypatch.setattr(mod, "PRUNE_FIRST", 0.01)
        monkeypatch.setattr(mod, "PRUNE_SECONDS", 0.01)
        monkeypatch.setattr(mod, "prune", did)
    monkeypatch.setattr(autoscale.autoscaler, "tick", did)
    monkeypatch.setattr(sleep, "sweep_once", did)
    monkeypatch.setattr(training_dispatch, "tick_and_poke", did)
    return {
        "liveness moves": lambda: liveness.run_forever(interval=0.01),
        "trials": lambda: trials.run_forever(interval=0.01),
        "training": lambda: training_dispatch.run_forever(interval=0.01),
        "batches": lambda: batches.Dispatcher().run_forever(),
        "videos": lambda: videojobs.run_forever(interval=0.01),
        "alerts": lambda: notify_events.run_forever(),
        "backups": lambda: backup_runs.run_forever(every=0.01),
        "request log prune": lambda: requestlog.prune_forever(),
        "batch files prune": lambda: batchfiles.prune_forever(),
        "notifications prune": lambda: outbox.prune_forever(),
        "autoscale": lambda: autoscale.run_forever(interval=0.01),
        "sleep": lambda: sleep.run_forever(interval=0.01),
    }


@pytest.mark.parametrize("name", extensions.LEADER_WORK)
def test_fy_ha_007_leader_only_loops_skip_their_work_unless_leading(owner, monkeypatch, name):
    """FY-HA-007: each leader-only loop asks the leader hook by its name every tick: told no, it keeps ticking and does
    none of its work; told yes, it does its work."""
    asked: list = []
    leading = {"on": False}
    # First, so the app's own loops (running beside the test) never see the work replaced while they lead.
    extensions.registry.leader(lambda n: asked.append(n) or leading["on"])
    work: list = []
    loops = _loops(monkeypatch, work)
    assert set(loops) == set(extensions.LEADER_WORK)
    asyncio.run(_ticks(loops[name](), name, asked, work, False))
    assert work == []
    leading["on"] = True
    asyncio.run(_ticks(loops[name](), name, asked, work, True))
    assert work


def test_fy_ha_008_trials_left_running_are_ended_at_a_start_only_by_the_leader(client, monkeypatch):
    """FY-HA-008: a server that starts while another one leads does not end the trials (the leader may be running
    them); without a hook, the start ends them as before."""
    opened = []
    real = trials.new_session
    monkeypatch.setattr(trials, "new_session", lambda: opened.append(1) or real())
    extensions.registry.leader(lambda name: name != "trials")
    assert trials.sweep_at_start() == 0 and opened == []
    extensions.registry.reset()
    assert trials.sweep_at_start() == 0 and opened == [1]


def test_fy_ha_009_extension_background_jobs_honour_leader_only(client, monkeypatch):
    """FY-HA-009: a background job registered leader_only skips its runs while the leader hook says no for
    "extension:<its name>", and runs once it says yes; a job without the flag runs whatever the hook says."""
    ran = {"leader": [], "every": []}

    def leader_job(db):
        ran["leader"].append(1)

    def every_job(db):
        ran["every"].append(1)

    reg = extensions.registry
    reg.background(leader_job, 0.01, leader_only=True)
    reg.background(every_job, 0.01)
    assert reg.leader_only_jobs == [leader_job] and [fn for fn, _ in reg.background_jobs] == [leader_job, every_job]
    leading = {"on": False}
    asked: list = []
    reg.leader(lambda name: asked.append(name) or leading["on"])

    async def run():
        tasks = [asyncio.create_task(extensions.run_background(fn, s, fn in reg.leader_only_jobs))
                 for fn, s in reg.background_jobs]
        try:
            await until(lambda: len(ran["every"]) >= 3 and asked.count(f"extension:{__name__}.{leader_job.__qualname__}") >= 3,
                        "three runs of the job for every server", timeout=5)   # timing: runs every 10 ms here
            assert ran["leader"] == []
            leading["on"] = True
            await until(lambda: ran["leader"], "the leader's job runs", timeout=5)   # timing: as above
        finally:
            for t in tasks:
                t.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)

    asyncio.run(run())
    # The app's own loops (running beside the test) ask the hook too, by their names: only the job without the flag
    # must never be asked.
    assert not any("every_job" in n for n in asked)


# ------------------------------------------------------------------ machines at the start
def test_fy_ha_010_a_startup_offline_hook_replaces_marking_every_machine_offline(client):
    """FY-HA-010: with a startup_offline hook the start marks only what the hook marks (machines another server holds
    stay online); without one, every machine is marked offline as before."""
    a = make_node("held-elsewhere")
    b = make_node("held-by-none")
    asked = []

    def hook(db):
        asked.append(db)
        db.get(Node, b).status = "offline"

    extensions.registry.startup_offline(hook)
    db = new_session()
    try:
        liveness.mark_all_offline(db)
        assert len(asked) == 1 and asked[0] is db
    finally:
        db.close()
    db = new_session()
    try:
        assert db.get(Node, a).status == "online" and db.get(Node, b).status == "offline"
    finally:
        db.close()
    extensions.registry.reset()
    db = new_session()
    try:
        liveness.mark_all_offline(db)
        assert db.get(Node, a).status == "offline"
    finally:
        db.close()


def test_fy_ha_011_liveness_still_marks_silent_machines_offline_on_every_server(owner, monkeypatch):
    """FY-HA-011: a server that does not lead still marks a silent machine offline (it closes its own connection to
    it); only the moves are the leader's."""
    nid = make_node("quiet")
    db = new_session()
    try:
        db.get(Node, nid).last_heartbeat_at = utcnow() - timedelta(seconds=120)
        db.commit()
    finally:
        db.close()
    moved = []
    monkeypatch.setattr(offline, "move_off", lambda db: moved.append(1))
    extensions.registry.leader(lambda name: False)
    liveness._sweep_once()
    db = new_session()
    try:
        assert db.get(Node, nid).status == "offline"
    finally:
        db.close()
    assert moved == []


def test_fy_ha_012_the_app_wires_an_installed_extensions_hooks_at_its_start(monkeypatch):
    """FY-HA-012: an installed extension's hooks take effect from the server's start: its startup_offline hook runs
    instead of marking every machine offline, and its leader_only background job waits while the leader hook says
    no, while its other job runs."""
    from types import SimpleNamespace

    from tests.conftest import make_client
    from tests.waits import wait_until

    calls = {"offline": 0, "leader_job": 0, "every_job": 0}

    def leader_job(db):
        calls["leader_job"] += 1

    def every_job(db):
        calls["every_job"] += 1

    def startup_offline(db):
        calls["offline"] += 1

    class Ext:
        name, version, requires = "ha-test", "0.0.1", extensions.__version__

        def register(self, reg):
            reg.leader(lambda name: not name.startswith("extension:"))
            reg.startup_offline(startup_offline)
            reg.background(leader_job, 0.01, leader_only=True)
            reg.background(every_job, 0.01)

    monkeypatch.setattr(extensions, "discover", lambda: [SimpleNamespace(name="ha-test", value="tests", load=Ext)])
    with make_client():
        assert calls["offline"] == 1
        wait_until(lambda: calls["every_job"] >= 3, "three runs of the job for every server")   # timing: every 10 ms
        assert calls["leader_job"] == 0


# ---------------------------------------------------------------- one server per database (1.8.0, #196 PR b)

pg_only = pytest.mark.skipif(not PG_URL, reason="PostgreSQL only (TEST_DATABASE_URL): the advisory lock")


@contextlib.contextmanager
def other_server(shared: bool = False):
    """Another server's hold on the database's server lock: its own connection, as another process would have."""
    from forgeyard import serverlock

    other = serverlock.ServerLock()
    saved = list(extensions.registry.several_servers_hooks)
    extensions.registry.several_servers_hooks[:] = [lambda: shared]
    try:
        other.claim()
    finally:
        extensions.registry.several_servers_hooks[:] = saved
    try:
        yield other
    finally:
        other.release()


@pg_only
def test_fy_ha_013_a_second_server_on_one_database_refuses_to_start(monkeypatch, caplog):
    """FY-HA-013: on PostgreSQL a server that finds another one on its database does not start: the app's start
    raises ServerRunning with a message that says what to do, and `forgeyard serve` exits 2 before it listens. Once
    the other server is gone, the start goes on."""
    import logging

    from forgeyard import cli, serverlock
    from tests.conftest import make_client

    with other_server():
        with pytest.raises(serverlock.ServerRunning) as e:
            with make_client():
                pass
        assert str(e.value) == serverlock.alone_message()
        assert "high_availability" in str(e.value) and "DATABASE_URL" in str(e.value)
        assert not serverlock.lock.held
        monkeypatch.setattr("uvicorn.Server.run", lambda self: pytest.fail("the second server must not start"))
        with caplog.at_level(logging.ERROR, logger="forgeyard"):
            assert cli._serve() == 2
        assert serverlock.alone_message() in caplog.messages
    with make_client() as c:
        assert c.get("/api/health").status_code == 200
        assert serverlock.lock.held and serverlock.lock.shared is False


@pg_only
def test_fy_ha_014_a_running_server_holds_the_database_until_it_stops():
    """FY-HA-014: the first server holds the database from its start: another one cannot start next to it, also one
    that would share it; when the first server stops, the lock is given back and the next one starts."""
    from forgeyard import serverlock
    from tests.conftest import make_client

    with make_client():
        assert serverlock.lock.held
        for shared in (False, True):
            other = serverlock.ServerLock()
            extensions.registry.several_servers_hooks[:] = [lambda shared=shared: shared]
            with pytest.raises(serverlock.ServerRunning) as e:
                other.claim()
            assert str(e.value) == (serverlock.shared_message() if shared else serverlock.alone_message())
            assert not other.held
        extensions.registry.several_servers_hooks[:] = []
    assert not serverlock.lock.held
    with other_server() as other:
        assert other.held


@pg_only
def test_fy_ha_015_servers_that_share_the_database_start_side_by_side_but_never_next_to_a_lone_one():
    """FY-HA-015: servers whose several_servers hooks all answer True share the lock with each other; a server that
    runs alone and a sharing one refuse each other, whichever starts first."""
    from forgeyard import serverlock

    with other_server(shared=True):
        extensions.registry.several_servers(lambda: True)
        serverlock.lock.claim()
        assert serverlock.lock.held and serverlock.lock.shared is True
        serverlock.lock.release()
        extensions.registry.reset()
        with pytest.raises(serverlock.ServerRunning, match="Another Forgeyard server is running"):
            serverlock.lock.claim()
    with other_server(shared=False):
        extensions.registry.several_servers(lambda: True)
        with pytest.raises(serverlock.ServerRunning) as e:
            serverlock.lock.claim()
        assert str(e.value) == serverlock.shared_message()


@pg_only
def test_fy_ha_016_a_killed_server_leaves_no_lock_behind():
    """FY-HA-016: PostgreSQL drops the lock with the connection that held it, so a server that died without a
    shutdown (its connection ended by the database) does not stop the next start."""
    from sqlalchemy import create_engine, text

    from forgeyard import serverlock

    held = serverlock.ServerLock()
    held.claim()
    pid = held.conn.execute(text("SELECT pg_backend_pid()")).scalar()
    held.conn.commit()
    with pytest.raises(serverlock.ServerRunning):
        serverlock.lock.claim()
    admin = create_engine(PG_URL)
    try:
        with admin.begin() as conn:
            assert conn.execute(text("SELECT pg_terminate_backend(:p)"), {"p": pid}).scalar()
        wait_until(lambda: not _pid_alive(admin, pid), "the killed server's session to end")   # timing: poll 10 ms
    finally:
        admin.dispose()
    serverlock.lock.claim()
    assert serverlock.lock.held
    with contextlib.suppress(Exception):
        held.release()


def _pid_alive(engine, pid: int) -> bool:
    from sqlalchemy import text

    with engine.connect() as conn:
        return bool(conn.execute(text("SELECT count(*) FROM pg_stat_activity WHERE pid = :p"), {"p": pid}).scalar())


@pytest.mark.skipif(bool(PG_URL), reason="SQLite only: one file, one server")
def test_fy_ha_017_sqlite_takes_no_lock():
    """FY-HA-017: on SQLite nothing changes: no lock is taken and a second start is not refused here."""
    from forgeyard import serverlock
    from tests.conftest import make_client

    with make_client() as c:
        assert c.get("/api/health").status_code == 200
        assert not serverlock.lock.held
        other = serverlock.ServerLock()
        other.claim()
        assert not other.held


def test_fy_ha_018_several_servers_and_stopping_hooks(monkeypatch, caplog):
    """FY-HA-018: the server shares its database only when a several_servers hook is installed and every one says
    True; one that raises counts as False. The stopping hooks run once at the shutdown, after the loops stopped and
    before the lock is given back; one that raises does not stop the next."""
    import logging
    from types import SimpleNamespace

    from forgeyard import serverlock
    from tests.conftest import make_client

    reg = extensions.registry
    assert reg.shares_database() is False
    reg.several_servers(lambda: True)
    assert reg.shares_database() is True
    reg.several_servers(lambda: False)
    assert reg.shares_database() is False
    reg.reset()

    def boom():
        raise RuntimeError("no database")

    reg.several_servers(boom)
    with caplog.at_level(logging.ERROR, logger="forgeyard"):
        assert reg.shares_database() is False
    assert any("several_servers hook" in m for m in caplog.messages)
    reg.reset()

    seen = []

    def failing():
        seen.append("failing")
        raise RuntimeError("lease table gone")

    def handover():
        seen.append(("handover", serverlock.lock.held))

    class Ext:
        name, version, requires = "ha-stop", "0.0.1", extensions.__version__

        def register(self, reg):
            reg.stopping(failing)
            reg.stopping(handover)

    monkeypatch.setattr(extensions, "discover", lambda: [SimpleNamespace(name="ha-stop", value="tests", load=Ext)])
    with make_client():
        assert seen == []
    assert seen == ["failing", ("handover", bool(PG_URL))]
    assert not serverlock.lock.held


# ------------------------------------------------------------------ the server lock while the server runs (#542)
def _lock_pid(lock) -> int:
    from sqlalchemy import text

    pid = lock.conn.execute(text("SELECT pg_backend_pid()")).scalar()
    lock.conn.commit()
    return pid


def _terminate(pid: int) -> None:
    """End a backend from outside, as PostgreSQL does at a restart or an idle_session_timeout."""
    from sqlalchemy import create_engine, text

    admin = create_engine(PG_URL)
    try:
        with admin.begin() as conn:
            assert conn.execute(text("SELECT pg_terminate_backend(:p)"), {"p": pid}).scalar()
        wait_until(lambda: not _pid_alive(admin, pid), "the terminated session to end")   # timing: poll 10 ms
    finally:
        admin.dispose()


def _holders() -> list[tuple[int, str]]:
    """(pid, mode) of every session that holds the server lock on this database, from pg_locks (which lists the
    whole PostgreSQL server: a server on another database holds its own lock under the same key)."""
    from sqlalchemy import text

    from forgeyard import serverlock

    with get_engine().connect() as conn:
        return [tuple(r) for r in conn.execute(text(
            "SELECT pid, mode FROM pg_locks WHERE locktype = 'advisory' AND granted AND objsubid = 1 "
            "AND database = (SELECT oid FROM pg_database WHERE datname = current_database()) "
            "AND classid::bigint = :hi AND objid::bigint = :lo"), {"hi": serverlock.KEY >> 32,
                                                                 "lo": serverlock.KEY & 0xFFFFFFFF}).all()]


@pg_only
@pytest.mark.parametrize("shared", [False, True])
def test_fy_ha_019_a_running_server_takes_its_lock_again_when_its_connection_ends(monkeypatch, caplog, shared):
    """FY-HA-019: the backend that holds a running server's lock is terminated: within a check the server holds the
    lock again, in the same mode, on a new connection, says so in its log, and a server it cannot share with is
    refused again. A sharing server takes it again next to another sharing server. Before the fix nothing checked:
    a second server started."""
    import logging

    from forgeyard import serverlock
    from tests.conftest import make_client

    monkeypatch.setattr(serverlock, "CHECK_S", 0.05)
    mode = "ShareLock" if shared else "ExclusiveLock"
    with contextlib.ExitStack() as stack:
        if shared:
            from types import SimpleNamespace

            class Ext:
                name, version, requires = "ha-share", "0.0.1", extensions.__version__

                def register(self, reg):
                    reg.several_servers(lambda: True)

            monkeypatch.setattr(extensions, "discover",
                                lambda: [SimpleNamespace(name="ha-share", value="tests", load=Ext)])
        stack.enter_context(make_client())
        if shared:   # after the start: the test's start puts a fresh copy of the database in place
            peer = stack.enter_context(other_server(shared=True))
        stack.enter_context(caplog.at_level(logging.INFO, logger="forgeyard"))
        saved = list(extensions.registry.several_servers_hooks)
        extensions.registry.several_servers_hooks[:] = []   # the ServerLock claimed below runs alone
        lock = serverlock.lock
        others = {_lock_pid(peer)} if shared else set()
        [old] = [p for p, m in _holders() if p not in others]   # (not through lock.conn: the check thread uses it)

        def taken_again() -> bool:
            mine = [(p, m) for p, m in _holders() if p not in others]
            return bool(mine) and mine[0][0] != old

        _terminate(old)
        # timing: one check every 50 ms here (CHECK_S); 10 s only bounds a slow CI database
        wait_until(taken_again, "the lock taken again", timeout=10)
        [(pid, got)] = [(p, m) for p, m in _holders() if p not in others]
        assert got == mode and lock.held and lock.shared is shared and not lock.lost
        with pytest.raises(serverlock.ServerRunning):
            serverlock.ServerLock().claim()
        extensions.registry.several_servers_hooks[:] = saved
    assert any("taking the lock again" in m for m in caplog.messages)
    assert any(f"holds the database's server lock again ({'shared' if shared else 'alone'})" in m
               for m in caplog.messages)
    assert _holders() == []   # given back at the stop (the other sharing server's too)


@pg_only
@pytest.mark.parametrize("shared", [False, True])
def test_fy_ha_020_a_server_whose_lock_another_server_took_stops(monkeypatch, caplog, shared):
    """FY-HA-020: while a server's lock connection was gone, a server that cannot share the database with it took the
    lock: the next check stops this server (once, with a log line that says why and what to do), keeps no lock and
    checks no more; the other server keeps the database. In both modes (alone next to a sharing server, sharing next
    to a lone one)."""
    import logging

    from forgeyard import serverlock

    stops = []
    monkeypatch.setattr(serverlock, "stop_server", lambda: stops.append(1))
    extensions.registry.several_servers_hooks[:] = [lambda: shared]
    lock = serverlock.lock
    lock.claim()
    extensions.registry.several_servers_hooks[:] = []
    assert lock.shared is shared
    _terminate(_lock_pid(lock))
    with other_server(shared=not shared) as other, caplog.at_level(logging.WARNING, logger="forgeyard"):
        assert lock.check() is False
        assert stops == [1] and lock.lost and not lock.held
        assert serverlock.lost_message(shared) in caplog.messages
        assert lock.check() is False and stops == [1]   # stopped once; nothing more is checked
        assert [p for p, _ in _holders()] == [_lock_pid(other)]


@pg_only
def test_fy_ha_021_while_the_database_cannot_be_reached_the_server_keeps_trying(monkeypatch, caplog):
    """FY-HA-021: the lock connection ended and the database cannot be reached for a while (PostgreSQL restarting):
    each check tries again and the server does not stop; once the database answers, the lock is taken again."""
    import logging

    from sqlalchemy.exc import OperationalError

    from forgeyard import db as fdb, serverlock

    stops = []
    monkeypatch.setattr(serverlock, "stop_server", lambda: stops.append(1))
    lock = serverlock.lock
    lock.claim()
    _terminate(_lock_pid(lock))
    real = fdb.get_engine
    down = {"on": True}

    class Down:
        def connect(self):
            raise OperationalError("connect", {}, Exception("the database system is starting up"))

    monkeypatch.setattr(fdb, "get_engine", lambda: Down() if down["on"] else real())
    with caplog.at_level(logging.WARNING, logger="forgeyard"):
        for _ in range(3):
            assert lock.check() is True and not lock.held
    assert stops == [] and not lock.lost
    assert sum("cannot be reached" in m for m in caplog.messages) == 3
    down["on"] = False
    assert lock.check() is True and lock.held and lock.shared is False
    assert [p for p, _ in _holders()] == [_lock_pid(lock)]
    with pytest.raises(serverlock.ServerRunning):
        serverlock.ServerLock().claim()


@pg_only
def test_fy_ha_022_serve_exits_2_after_stopping_for_another_server(monkeypatch):
    """FY-HA-022: `forgeyard serve` whose server stopped because another server took the database exits 2, like a
    second server refused at its start; a server stopped normally exits 0."""
    from forgeyard import cli, serverlock

    monkeypatch.setattr(serverlock, "stop_server", lambda: None)
    holder = {}

    def lost_while_running(self):
        _terminate(_lock_pid(serverlock.lock))
        holder["other"] = other = serverlock.ServerLock()
        other.claim()
        assert serverlock.lock.check() is False

    monkeypatch.setattr("uvicorn.Server.run", lost_while_running)
    try:
        assert cli._serve() == 2
    finally:
        holder["other"].release()
    serverlock.lock.reset()
    monkeypatch.setattr("uvicorn.Server.run", lambda self: None)
    assert cli._serve() == 0


# ------------------------------------------------------------------ GPU hours with several servers (#196)
def test_fy_ha_023_gpu_time_held_is_counted_by_the_leader_busy_time_by_every_server(chat):  # noqa: F811
    """FY-HA-023: two servers' meters see the same replica for 60 s, busy 20 s through each server: the GPU time held is
    counted once (the leader's, 60,000 ms), the busy time twice over (each server's own 20,000 ms). A meter on a server
    that does not lead adds no held time, also for a CPU replica's RAM × time; without a hook, a meter counts both (one
    server, as before)."""
    from tests.test_gpu_hours import hold, rows

    uid = hold("chat", cards=[4], share="exclusive")
    other_server_thread = threading.local()   # set while the other server's meter samples, in this thread only
    extensions.registry.leader(lambda name: name != "gpu hours" or not getattr(other_server_thread, "on", False))
    other_busy = {"ms": 0.0}

    def other_take(u):
        got, other_busy["ms"] = other_busy["ms"], 0.0
        return got if u == uid else 0.0

    other = gpu_hours.Meter(clock=lambda: chat.clock.t[0], busy=other_take)

    def flush_other():
        other_server_thread.on = True      # the other server does not lead
        db = new_session()
        try:
            other.collect(db)
            db.commit()
            other.committed()
        finally:
            db.close()
            other_server_thread.on = False

    recorder.flush()
    flush_other()                # both meters see the replica from here
    assert rows() == []          # nothing held yet: counting starts at the next writes
    b = chat.clock.busy
    b.acquire(uid)
    chat.clock.t[0] += 20
    b.release(uid)               # 20 s busy through the leader
    other_busy["ms"] = 20.0      # and 20 s through the other server
    chat.clock.t[0] += 40
    recorder.flush()
    flush_other()
    [row] = rows()
    assert row.gpu_ms == 60_000
    assert row.busy_ms == 2 * 20_000

    # A meter that does not lead: no held time, also no RAM × time; busy time still counted.
    from forgeyard.db import Replica

    db = new_session()
    try:
        r = db.scalar(select(Replica).where(Replica.uid == uid))
        add_cpu = gpu_hours.Meter()
        add_cpu._add_replica(r, 1, 0, "2026-01-01", 10.0, 0.5, {}, {}, False)
        r.gpus = []
        r.vram = 2 * 1024**3
        add_cpu._add_replica(r, 1, 0, "2026-01-01", 10.0, 0.5, {}, {}, False)
        db.rollback()
    finally:
        db.close()
    slots = list(add_cpu._pending.values())
    assert [(a.gpu_ms, a.ram_mib_ms, a.busy_ms) for a in slots] == [(0.0, 0.0, 5_000.0), (0.0, 0.0, 5_000.0)]

    extensions.registry.reset()   # no hook: one server counts both
    chat.clock.t[0] += 10
    recorder.flush()
    assert rows()[0].gpu_ms - row.gpu_ms == 10_000


@pg_only
def test_fy_ha_024_a_lock_connection_that_answers_without_the_lock_counts_as_gone(monkeypatch):
    """FY-HA-024: the lock connection still answers but its session no longer holds the lock (a pooler in
    transaction mode handed the connection another backend): the check takes the lock again, as for a connection that
    ended."""
    from sqlalchemy import func, select

    from forgeyard import serverlock

    lock = serverlock.lock
    lock.claim()
    pid = _lock_pid(lock)
    assert lock.conn.execute(select(func.pg_advisory_unlock(serverlock.KEY))).scalar() is True
    lock.conn.commit()
    assert _holders() == []
    assert lock.check() is True
    [(holder, mode)] = _holders()
    assert holder != pid and mode == "ExclusiveLock" and lock.held


@pg_only
@pytest.mark.parametrize("shared", [False, True])
def test_fy_ha_055_a_stopped_servers_lock_is_free_before_its_session_ends(monkeypatch, shared):
    """FY-HA-055: when a server stops, the next server can take the database at once, even while the stopped one's
    session has not ended yet (the database ends it a moment after the client hangs up). Before the fix a restart in
    that moment was refused as "another server is running"."""
    from forgeyard import serverlock

    kept = []
    monkeypatch.setattr(serverlock, "_close", kept.append)   # the session lives on, as before the database ends it
    extensions.registry.several_servers_hooks[:] = [lambda: shared]
    lock = serverlock.lock
    lock.claim()
    extensions.registry.several_servers_hooks[:] = []
    pid = _lock_pid(lock)
    lock.release()
    try:
        assert kept and _pid_alive(get_engine(), pid)
        with other_server() as other:   # one that runs alone: refused by any holder, shared or not
            assert [p for p, _ in _holders()] == [_lock_pid(other)]
    finally:
        monkeypatch.undo()
        for conn in kept:
            serverlock._close(conn)

