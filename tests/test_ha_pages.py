"""Several servers on one database: what the pages show (#546, FY-HA-048 on). The deployment page's autoscaling status
is the leader's on every server (the leader's `Autoscaler.report()`, read elsewhere through the `peers` view's
`scaling`), and a machine whose agent is connected to another server reads as connected, with its stop, download and
not-picked-up texts written from that, and `on_other_server` for the machine page.

Expected values come from the issue (every server shows what all servers know; one server unchanged) and the rules
of each piece (FY-ASC-*, FY-SLP-*, FY-PICK-*). "Another server" is a second Autoscaler in this process with no watches
(it does not lead), or this server in shared mode (`serverlock.lock.shared`) with an online machine whose agent is not
connected here."""

from __future__ import annotations

import json
from datetime import timedelta

import pytest

from forgeyard import extensions, serverlock
from forgeyard.db import Node, Replica, new_session, utcnow
from forgeyard.machines.hub import hub
from forgeyard.workloads import autoscale, sleep
from forgeyard.workloads.autoscale import Autoscaler
from tests.test_autoscale import Clock, FakeGateway, _dep, cpus, no_background_scaler, run, two  # noqa: F401
from tests.test_deploy_edit import CPU_BODY, ready, rows
from tests.test_scheduler import MODELS, deploy
from tests.workload_helpers import create_workload, make_node, service

STOP_OFFLINE = "the machine is offline; it stops when the agent reconnects"


class Reports(extensions.Peers):
    """A peers view that answers the leader's reports (what the enterprise package reads from its row)."""

    def __init__(self, reports: dict):
        self.reports = reports

    def scaling(self, dep_id):
        return self.reports.get(str(dep_id))


# ---------------------------------------------------------------- the deployment page's autoscaling status
def test_fy_ha_048_a_server_that_does_not_lead_shows_the_leaders_autoscaling_status(cpus, run, monkeypatch):  # noqa: F811
    """FY-HA-048: the leader's report is JSON; a server without watches (it does not lead) shows from it the same
    load, per replica, wanted, room, paused, last decision and drain (its in-flight count from its own balancers) as
    the leader, on the API too. Without a report (one server, or no view) it shows the setting only, as before."""
    c, a, b = cpus
    d = two(c, run)
    assert run.run(596) == []
    done = run.run(4)
    assert done and done[0].startswith("Draining replica 1"), done
    uid = rows("chat")[1].uid
    run.gw.flight = {uid: 1}
    leader = run.scaler.status(_dep("chat"))
    assert leader["draining"]["replica"] == 1 and leader["last"]["text"].startswith("Draining replica 1")
    assert leader["load"] == 0 and leader["wanted"] == 1
    leader_api = c.get(f"/api/deployments/{d['id']}").json()["deployment"]["autoscale"]

    reports = json.loads(json.dumps(run.scaler.report()))   # through the database as JSON
    assert set(reports) == {str(d["id"])}
    elsewhere = FakeGateway()
    other = Autoscaler(elsewhere, Clock())
    alone = other.status(_dep("chat"))
    assert (alone["on"], alone["replicas"], alone["ready"]) == (True, 2, 2)
    assert all(alone[k] is None for k in ("load", "per_replica", "wanted", "draining", "room", "paused", "last"))

    extensions.registry.peers(lambda: Reports(reports))
    elsewhere.flight = {uid: 1}
    assert other.status(_dep("chat")) == leader
    monkeypatch.setattr(autoscale, "autoscaler", other)
    assert c.get(f"/api/deployments/{d['id']}").json()["deployment"]["autoscale"] == leader_api
    # A deployment the leader does not report (another one, or its autoscaling off): nothing from elsewhere.
    extensions.registry.reset()
    extensions.registry.peers(lambda: Reports({}))
    assert other.status(_dep("chat"))["load"] is None


def test_fy_ha_049_the_leaders_report_counts_the_replicas_that_stay(cpus, run):  # noqa: F811
    """FY-HA-049: the report's load leaves out the replica being drained (as `status` does), names the drained
    replica's uid and ordinal, and is empty on a server without watches (one that stepped down)."""
    c, a, b = cpus
    two(c, run)
    uid1 = rows("chat")[1].uid
    (one,) = run.scaler.report().values()
    assert one["draining"] is None and one["load"] > 0      # the load that scaled it up, still in the window
    assert run.run(538) == []
    run.gw.flight = {uid1: 1}                 # a stream on the replica that goes (FY-ASC-011)
    assert run.run(60) == []
    done = run.run(2)
    assert done and done[0].startswith("Draining replica 1"), done
    run.gw.flight = {uid1: 3}                 # in flight on the drained one: not load
    run.run(2)
    (one,) = run.scaler.report().values()
    assert one["draining"]["uid"] == uid1 and one["draining"]["replica"] == 1
    assert one["load"] == 0 == run.scaler.status(_dep("chat"))["load"]
    run.scaler.step_down()
    assert run.scaler.report() == {}


# ---------------------------------------------------------------- a machine held by another server
def test_fy_ha_050_a_machine_held_by_another_server_reads_as_connected(owner, monkeypatch):
    """FY-HA-050: on a server that shares its database, an online machine whose agent is not connected here is
    `connected` with `on_other_server` on the machines API, `connected` on a replica's machine and its cache; offline, it is neither. A lone
    server answers as before (not connected, no other server)."""
    nid = make_node("held-there")
    w = create_workload(owner, service("web"))["workload"]

    def machine():
        return next(m for m in owner.get("/api/machines").json()["machines"] if m["id"] == nid)

    def replica_machine():
        return owner.get(f"/api/workloads/{w['id']}").json()["workload"]["replica_list"][0]["machine"]

    def cache_connected():
        return owner.get(f"/api/machines/{nid}/cache").json()["connected"]

    assert (machine()["connected"], machine()["on_other_server"]) == (False, False)
    assert replica_machine()["connected"] is False and cache_connected() is False
    monkeypatch.setattr(serverlock.lock, "shared", True)
    assert (machine()["connected"], machine()["on_other_server"]) == (True, True)
    assert replica_machine()["connected"] is True and cache_connected() is True
    db = new_session()
    try:
        db.get(Node, nid).status = "offline"
        db.commit()
    finally:
        db.close()
    assert (machine()["connected"], machine()["on_other_server"]) == (False, False)
    assert replica_machine()["connected"] is False


def test_fy_ha_051_a_stop_on_another_servers_machine_has_no_offline_reason(cpus, monkeypatch):  # noqa: F811
    """FY-HA-051: Stop on a server that shares its database, for a replica whose machine is online through another
    server, leaves no "the machine is offline" reason (the stop reaches the agent through the other server); on a
    lone server the reason says it stops when the agent reconnects, as before."""
    c, a, b = cpus
    ids = {}
    for name in ("lone", "shared"):
        ids[name] = deploy(c, name, **CPU_BODY)["deployment"]["id"]
        ready(name, 0)
    assert c.post(f"/api/deployments/{ids['lone']}/stop").status_code == 200
    assert rows("lone")[0].reason == STOP_OFFLINE
    monkeypatch.setattr(serverlock.lock, "shared", True)
    assert c.post(f"/api/deployments/{ids['shared']}/stop").status_code == 200
    r = rows("shared")[0]
    assert r.state == "stopping" and r.reason is None


def test_fy_ha_052_the_idle_sweeper_on_a_leader_without_the_agent_writes_no_offline_reason(cpus, monkeypatch):  # noqa: F811
    """FY-HA-052: a deployment put to sleep by a leader that does not hold its machine's agent (online through another
    server) has no "the machine is offline" reason; a lone server's sweeper writes it, as before (FY-SLP-003's
    machines have no agent connected here)."""
    c, a, b = cpus
    params = {**CPU_BODY["params"], "sleep_when_idle": True}
    for name in ("one", "two"):
        deploy(c, name, **{**CPU_BODY, "params": params})
        ready(name, 0)
    later = utcnow() + timedelta(minutes=31)
    db = new_session()
    try:   # only "one" is idle for the first pass
        from forgeyard.db import Deployment

        two_id = db.query(Deployment).filter(Deployment.name == "two").one().id
    finally:
        db.close()
    sleep.idle.used([two_id], at=later)
    assert sleep.sweep_once(later) == ["one"]
    assert rows("one")[0].reason == STOP_OFFLINE
    monkeypatch.setattr(serverlock.lock, "shared", True)
    assert sleep.sweep_once(later + timedelta(minutes=31)) == ["two"]
    r = rows("two")[0]
    assert r.state == "stopping" and r.reason is None


def test_fy_ha_053_a_replica_not_picked_up_and_a_download_on_another_servers_machine(owner, monkeypatch):
    """FY-HA-053: on a server that shares its database, a replica placed on a machine held by another server and not
    taken for 2 minutes is shown as not picked up (as on the server that holds it), the download dialogs (a model's,
    an engine's) offer that machine (not "offline") and a download under way there is not "waiting for it to come online"; a lone server
    shows them as before (its agent is not connected)."""
    from forgeyard.db import CatalogModel, ModelDownload
    from forgeyard.models import prefetch
    from tests.test_scheduler import seed_catalog

    seed_catalog()
    nid = make_node("held-there", features=(*MODELS, "prefetch"))
    w = create_workload(owner, service("web"))["workload"]
    db = new_session()
    try:
        r = db.query(Replica).filter(Replica.workload_id == w["id"]).one()
        assert r.node_id == nid
        r.state, r.started_at, r.reason = "pending", None, None
        r.updated_at = utcnow() - timedelta(minutes=3)
        db.commit()
    finally:
        db.close()

    def picked():
        return owner.get(f"/api/workloads/{w['id']}").json()["workload"]["replica_list"][0]["not_picked_up"]

    def target():
        db = new_session()
        try:
            out = prefetch.target(db, db.get(Node, nid), db.query(CatalogModel).first(), None)
            return out["state"], out["connected"]
        finally:
            db.close()

    def engine():
        from forgeyard.models.catalog import get_recipe

        db = new_session()
        try:
            out = prefetch.engine_target(db, db.get(Node, nid), get_recipe(db, "vllm"))
            return out["state"], out["connected"]
        finally:
            db.close()

    db = new_session()
    try:
        db.add(ModelDownload(model_id=db.query(CatalogModel).first().id, node_id=nid, state="downloading", requested_by="owner"))
        db.commit()
    finally:
        db.close()

    def download():
        db = new_session()
        try:
            out = prefetch.row_out(db.query(ModelDownload).one())
            return out["machine"]["connected"], out["waiting"]
        finally:
            db.close()

    assert picked() is None
    assert target() == ("offline", False) and engine() == ("offline", False)
    assert download() == (False, "waiting for held-there to come online; the download goes on from where it was")
    monkeypatch.setattr(serverlock.lock, "shared", True)
    assert "has not taken this replica for 3 minutes" in picked()
    assert download() == (True, None)
    state, connected = target()
    assert (state, connected) == ("ok", True)
    assert engine() == ("ok", True)


def test_fy_ha_054_connected_anywhere_is_connected_on_a_lone_server(owner, monkeypatch):
    """FY-HA-054: `connected_anywhere` is `connected` on a server alone on its database (an online machine with no
    agent here is not connected), and adds `held_elsewhere` only in shared mode: a model page's machine and its
    engine image note follow it."""
    from forgeyard.models import pages
    from forgeyard.models.catalog import get_recipe
    from tests.test_scheduler import seed_catalog

    seed_catalog()
    nid = make_node("box")
    db = new_session()
    try:
        node = db.get(Node, nid)
        vllm = get_recipe(db, "vllm")
        image = next(v for v in vllm.variants if v.runtime == "container")

        def page():
            return pages.node_out(node)["connected"], pages.engine_there(node, vllm, image)["note"]

        assert hub.connected_anywhere(node) is False and hub.held_elsewhere(node) is False
        assert page() == (False, "Its images were never listed: they are once its agent is connected.")
        monkeypatch.setattr(serverlock.lock, "shared", True)
        assert hub.connected_anywhere(node) is True
        assert page() == (True, "Its images are not listed yet.")
    finally:
        db.close()


@pytest.fixture(autouse=True)
def _alone_after():
    yield
    extensions.registry.reset()
