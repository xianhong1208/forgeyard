"""1.7.3 (#533): removing a machine unpins the deployments pinned to it (FY-UNPIN-*).
Before, such a deployment kept naming the removed machine: it waited for it forever and its edit page answered
404 `machine_not_found` on every change, with no way out. Now it is placed automatically, its GPU choice dropped, and
the removal, the audit record and the deployment's events say so. Migration 0035 repairs the rows left before 1.7.3.
"""
from __future__ import annotations

import pytest
from sqlalchemy import select, text

from forgeyard.db import AuditEvent, Workload, get_engine, new_session
from forgeyard.workloads import placement
from tests.conftest import server_stopped
from tests.test_deploy_edit import rows, sweep
from tests.test_gpu_choice import GGUF, KEY4
from tests.test_scheduler import MODELS, deploy, seed_catalog
from tests.workload_helpers import make_node


@pytest.fixture(autouse=True)
def no_memory_of_machines():
    placement._previous.clear()
    yield
    placement._previous.clear()


@pytest.fixture()
def two(owner):
    """Two 8 x A100 machines where Forgeyard may use #4 and #5."""
    seed_catalog()
    return owner, make_node("a100", allowlist=[4, 5], features=MODELS), make_node("b100", allowlist=[4, 5],
                                                                                  features=MODELS)


def pinned_deployment(c, nid: int, name: str = "pinned") -> dict:
    d = deploy(c, name, **GGUF, machine_id=nid, gpu_keys=[KEY4], params={"gpus": 1})["deployment"]
    sweep()
    assert [r.node_id for r in rows(d["workload"]["name"])] == [nid]
    return d


def audit(action: str) -> list[dict]:
    db = new_session()
    try:
        return [a.detail for a in db.scalars(select(AuditEvent).where(AuditEvent.action == action))]
    finally:
        db.close()


def test_fy_unpin_001_removing_the_machine_places_its_pinned_deployment_automatically(two):
    """FY-UNPIN-001: the removal answers the unpinned deployments and records them; the deployment has no machine
    and no GPU choice, an event says why, it is placed on the other machine, and its edit page saves again."""
    c, nid, other = two
    d = pinned_deployment(c, nid)
    keep = pinned_deployment(c, other, "stays")
    r = c.delete(f"/api/machines/{nid}")
    assert r.status_code == 200 and r.json()["unpinned"] == [d["workload"]["name"]]
    assert audit("machine.removed")[0]["unpinned"] == [d["workload"]["name"]]
    got = c.get(f"/api/deployments/{d['id']}").json()
    assert got["deployment"]["pinned"] is None and got["deployment"]["gpu_keys"] == []
    assert any(e["kind"] == "unpinned" and "a100" in e["message"] for e in got["events"])
    sweep()
    assert [r.node_id for r in rows(d["workload"]["name"])] == [other]
    dry = c.patch(f"/api/deployments/{d['id']}", json={"params": {"context": 2048}, "dry_run": True})
    assert dry.status_code == 200, dry.text
    # A deployment pinned to another machine keeps its pin and its card.
    stays = c.get(f"/api/deployments/{keep['id']}").json()["deployment"]
    assert stays["pinned"]["id"] == other and stays["gpu_keys"] == [KEY4]


def test_fy_unpin_002_removing_a_machine_nothing_is_pinned_to_unpins_nothing(two):
    """FY-UNPIN-002: no pinned deployment: the answer lists none and the audit record has no `unpinned`."""
    c, nid, other = two
    pinned_deployment(c, other)
    r = c.delete(f"/api/machines/{nid}")
    assert r.status_code == 200 and r.json()["unpinned"] == []
    assert "unpinned" not in audit("machine.removed")[0]


def test_fy_unpin_003_cards_named_on_the_removed_machine_become_a_count(two):
    """FY-UNPIN-003: a workload that named cards by index on the machine (an older spec) asks for that many cards
    anywhere, so it still validates and is placed."""
    c, nid, other = two
    d = pinned_deployment(c, nid)
    db = new_session()
    try:
        w = db.scalar(select(Workload).where(Workload.name == d["workload"]["name"]))
        gpus = w.spec["resources"]["gpus"]
        w.spec = dict(w.spec, resources=dict(w.spec["resources"], gpus=dict(gpus, count=None, indices=[4])))
        db.commit()
    finally:
        db.close()
    assert c.delete(f"/api/machines/{nid}").status_code == 200
    db = new_session()
    try:
        spec = db.scalar(select(Workload.spec).where(Workload.name == d["workload"]["name"]))
    finally:
        db.close()
    assert spec["machine_id"] is None
    assert spec["resources"]["gpus"]["indices"] is None and spec["resources"]["gpus"]["count"] == 1
    sweep()
    assert [r.node_id for r in rows(d["workload"]["name"])] == [other]


def test_fy_unpin_004_the_migration_repairs_deployments_left_pinned_to_a_removed_machine(two):
    """FY-UNPIN-004: a database from before 0035 where a removed machine is still named: the upgrade unpins that
    deployment (no GPU choice, an event) and leaves one pinned to a machine that exists as it was."""
    from alembic import command

    from forgeyard.migrate import alembic_config

    c, nid, other = two
    d = pinned_deployment(c, nid)
    keep = pinned_deployment(c, other, "stays")

    def migrate(how, target):
        cfg = alembic_config()
        with get_engine().begin() as conn:
            cfg.attributes["connection"] = conn
            how(cfg, target)

    with server_stopped(c):
        migrate(command.downgrade, "0034_lora_adapters")
        with get_engine().begin() as conn:   # what a removal before 1.7.3 left: the machine gone, the pin kept
            conn.execute(text("DELETE FROM replicas WHERE node_id = :n"), {"n": nid})
            conn.execute(text("DELETE FROM accelerators WHERE node_id = :n"), {"n": nid})
            conn.execute(text("DELETE FROM nodes WHERE id = :n"), {"n": nid})
        migrate(command.upgrade, "head")
    got = c.get(f"/api/deployments/{d['id']}").json()
    assert got["deployment"]["pinned"] is None and got["deployment"]["gpu_keys"] == []
    assert any(e["kind"] == "unpinned" for e in got["events"])
    stays = c.get(f"/api/deployments/{keep['id']}").json()
    assert stays["deployment"]["pinned"]["id"] == other and stays["deployment"]["gpu_keys"] == [KEY4]
    assert not any(e["kind"] == "unpinned" for e in stays["events"])
