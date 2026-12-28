"""1.7.0 (#433): choosing the GPUs of a deployment pinned to one machine (FY-GPUC-*).

The deploy form, with one machine named, offers Automatic (any allowed card, as before) or some of that machine's
allowed cards. The choice is stored by accelerator key ("<vendor>:<uuid>"), never by index; the scheduler places a
replica only on the chosen cards, says why when they cannot hold it, and never moves it to another card by itself.
"""

from __future__ import annotations

import copy

import pytest
from sqlalchemy import select

from forgeyard.db import Accelerator, Deployment, Node, new_session
from forgeyard.machines import store
from forgeyard.machines.messages import InventoryIn
from forgeyard.workloads import placement
from tests.conftest import server_stopped
from tests.test_deploy_edit import card, rows, set_replica, sweep
from tests.test_scheduler import MODELS, deploy, seed_catalog
from tests.workload_helpers import fixture, make_node

GIB = 1024**3
# Card #4 of the simulated 8 x A100 (nvidia-a100x8): 45 GiB free; #5: 14 GiB free.
KEY4 = "nvidia:GPU-b7b76308-f240-5154-a1cf-fce203592490"
KEY5 = "nvidia:GPU-7ce30e55-b2f6-5cd2-9f5a-c6dbc13f9f94"
KEY0 = "nvidia:GPU-2eee5cf1-10e5-5231-be07-cf90ee0fd99e"
GGUF = {"model": "qwen3-1.7b-gguf", "recipe": "llama-cpp"}


@pytest.fixture(autouse=True)
def no_memory_of_machines():
    placement._previous.clear()
    yield
    placement._previous.clear()


@pytest.fixture()
def box(owner):
    """An 8 x A100 machine where Forgeyard may use #4 and #5. Binpack (Automatic) takes #5, the tighter one."""
    seed_catalog()
    nid = make_node("a100", allowlist=[4, 5], features=MODELS)
    return owner, nid


def stored_keys(name: str) -> list:
    db = new_session()
    try:
        return db.scalar(select(Deployment.gpu_keys).where(Deployment.name == name))
    finally:
        db.close()


def gpus_of(name: str, ordinal: int = 0) -> list[tuple[str, int]]:
    r = rows(name)[ordinal]
    return [(g["key"], g["index"]) for g in r.gpus or []]


def stop(c, d: dict) -> None:
    """Stop the deployment, and its agent confirms that its replicas stopped (their cards are free again)."""
    assert c.post(f"/api/deployments/{d['id']}/stop").status_code == 200
    for r in rows(d["name"]):
        set_replica(d["name"], r.ordinal, state="stopped")


def get(c, dep_id: int) -> dict:
    return c.get(f"/api/deployments/{dep_id}").json()["deployment"]


def test_fy_gpuc_001_automatic_places_as_before(box):
    """FY-GPUC-001: without a GPU choice (pinned machine or not), nothing changes: the replica binpacks onto #5, the
    deployment stores an empty choice and the API answers it as []."""
    c, nid = box
    d = deploy(c, "auto", **GGUF, machine_id=nid, params={"gpus": 1})["deployment"]
    assert gpus_of("auto") == [(KEY5, 5)]
    assert stored_keys("auto") == [] and d["gpu_keys"] == []
    assert get(c, d["id"])["pinned"] == {"id": nid, "name": "a100"} and get(c, d["id"])["gpu_choice"] == []
    free = deploy(c, "anywhere", **GGUF, params={"gpus": 1, "share": "vram"})["deployment"]
    assert free["gpu_keys"] == [] and free["pinned"] is None


def test_fy_gpuc_002_a_chosen_card_is_used_and_stored_by_its_key(box):
    """FY-GPUC-002: choosing #4 (which binpack would not take) places the replica on #4, in the estimate too; the
    deployment stores the card's key, not its index, and the page shows the card."""
    c, nid = box
    body = {"name": "pinned", **GGUF, "machine_id": nid, "params": {"gpus": 1}, "gpu_keys": [KEY4]}
    est = c.post("/api/deployments/estimate", json=body).json()
    assert est["placement"]["fits"] is True and est["placement"]["placed"][0]["gpus"] == [4]
    d = deploy(c, **{k: v for k, v in body.items() if k != "name"}, name="pinned")["deployment"]
    assert gpus_of("pinned") == [(KEY4, 4)]
    assert stored_keys("pinned") == [KEY4] and d["gpu_keys"] == [KEY4]
    assert get(c, d["id"])["gpu_choice"] == [{"key": KEY4, "index": 4, "vendor": "nvidia",
                                                  "model": "NVIDIA A100 80GB PCIe", "state": "ok"}]
    events = [e["message"] for e in c.get(f"/api/deployments/{d['id']}").json()["events"]]
    assert any("placed on a100 with GPU #4" in m for m in events)


def test_fy_gpuc_003_chosen_cards_too_small_wait_and_never_move(box):
    """FY-GPUC-003: when the chosen card cannot hold the replica, the deploy is refused with the reason (naming the
    choice); with wait it is created and stays unplaced with that reason, though #5 would fit."""
    c, nid = box
    card(nid, 4, vram_free=1 * GIB)
    body = {"name": "tight", **GGUF, "machine_id": nid, "params": {"gpus": 1}, "gpu_keys": [KEY4]}
    r = c.post("/api/deployments", json=body)
    assert r.status_code == 409 and r.json()["detail"]["code"] == "does_not_fit"
    (m,) = r.json()["detail"]["machines"]
    assert "available: #4 0.50 GiB" in m["reason"] and m["reason"].endswith("(its GPU choice: #4 only)")
    deploy(c, **{**body, "wait": True})
    sweep()
    rep = rows("tight")[0]
    assert rep.node_id is None and rep.gpus == []
    assert rep.reason.startswith("Cannot be placed: ") and "(its GPU choice: #4 only)" in rep.reason
    assert c.post("/api/deployments/estimate", json={**body, "gpu_keys": []}).json()["placement"]["placed"][0]["gpus"] == [5]


def test_fy_gpuc_004_a_choice_is_checked_before_anything_is_saved(box):
    """FY-GPUC-004: refused with 422 and a code: a card the machine does not have (or its CPU row), a card not on its
    allowlist, a choice without a machine, a choice for a CPU deployment, fewer cards than one replica needs."""
    c, nid = box

    def code(**kw):
        body = {"name": "x", **GGUF, "machine_id": nid, "params": {"gpus": 1}, **kw}
        r = c.post("/api/deployments", json=body)
        assert r.status_code in (404, 422), r.text
        return r.json()["detail"]["code"]

    assert code(gpu_keys=["nvidia:GPU-nope"]) == "unknown_gpu"
    assert code(gpu_keys=["cpu:0"]) == "unknown_gpu"
    assert code(gpu_keys=[KEY0]) == "gpu_not_allowed"
    assert code(gpu_keys=[KEY4], machine_id=None) == "gpu_choice_needs_machine"
    assert code(gpu_keys=[KEY4], params={"gpus": 0, "threads": 2}) == "gpu_choice_cpu"
    assert code(gpu_keys=[KEY4], params={"gpus": 2}) == "too_few_gpus"
    assert code(gpu_keys=[KEY4, KEY4], params={"gpus": 2}) == "too_few_gpus"   # the same card twice is one card
    db = new_session()
    try:
        assert db.scalars(select(Deployment)).all() == []
    finally:
        db.close()


def test_fy_gpuc_005_a_card_off_the_allowlist_is_named_on_the_page(box):
    """FY-GPUC-005: a chosen card taken off the machine's allowlist while the deployment was stopped: on start the
    replica stays unplaced and says which card and why, and the page marks the card "not_allowed"."""
    c, nid = box
    d = deploy(c, "p", **GGUF, machine_id=nid, params={"gpus": 1}, gpu_keys=[KEY4])["deployment"]
    stop(c, d)
    assert c.put(f"/api/machines/{nid}/gpu-allowlist", json={"keys": [KEY5]}).status_code == 200
    assert c.post(f"/api/deployments/{d['id']}/start").status_code == 200
    sweep()
    rep = rows("p")[0]
    assert rep.node_id is None
    assert "chosen GPU #4 is no longer allowed for Forgeyard here; it needs 1 GPU of its GPU choice, 0 left" in rep.reason
    assert [g["state"] for g in get(c, d["id"])["gpu_choice"]] == ["not_allowed"]
    # Back on the list: placed on #4 again.
    assert c.put(f"/api/machines/{nid}/gpu-allowlist", json={"keys": [KEY4, KEY5]}).status_code == 200
    sweep()
    assert gpus_of("p") == [(KEY4, 4)]


def test_fy_gpuc_006_a_card_gone_from_the_machine_is_named_on_the_page(box):
    """FY-GPUC-006: the machine no longer reports a chosen card: the replica stays unplaced, the reason names the
    card by its key, the page marks it "gone"; the other cards are not used."""
    c, nid = box
    d = deploy(c, "p", **GGUF, machine_id=nid, params={"gpus": 1}, gpu_keys=[KEY4])["deployment"]
    stop(c, d)
    report = copy.deepcopy(fixture("nvidia-a100x8"))
    report["accelerators"] = [a for a in report["accelerators"] if a["key"] != KEY4]
    _report(nid, report["accelerators"])
    assert c.post(f"/api/deployments/{d['id']}/start").status_code == 200
    sweep()
    rep = rows("p")[0]
    assert rep.node_id is None and f"chosen GPU {KEY4} is no longer on this machine" in rep.reason
    assert get(c, d["id"])["gpu_choice"] == [{"key": KEY4, "index": None, "vendor": "nvidia", "model": None,
                                                  "state": "gone"}]


def test_fy_gpuc_007_the_card_is_found_by_its_key_when_indexes_change(box):
    """FY-GPUC-007: after a reboot the driver numbers the cards another way (#4 and #5 swap): the replica goes to the
    card it chose, now #5, not to whatever is #4 now."""
    c, nid = box
    d = deploy(c, "p", **GGUF, machine_id=nid, params={"gpus": 1}, gpu_keys=[KEY4])["deployment"]
    stop(c, d)
    db = new_session()
    try:
        a4 = db.scalar(select(Accelerator).where(Accelerator.node_id == nid, Accelerator.key == KEY4))
        a5 = db.scalar(select(Accelerator).where(Accelerator.node_id == nid, Accelerator.key == KEY5))
        a4.index, a5.index = 5, 4
        db.commit()
    finally:
        db.close()
    assert c.post(f"/api/deployments/{d['id']}/start").status_code == 200
    sweep()
    assert gpus_of("p") == [(KEY4, 5)]
    assert get(c, d["id"])["gpu_choice"][0]["index"] == 5


def test_fy_gpuc_008_two_gpus_from_the_chosen_cards_and_a_second_replica_waits(box):
    """FY-GPUC-008: a replica takes as many chosen cards as it needs GPUs; an exclusive second replica finds the
    chosen cards taken and waits with the reason (the other allowed cards are not used)."""
    c, nid = box
    deploy(c, "two", **GGUF, machine_id=nid, params={"gpus": 2}, gpu_keys=[KEY4, KEY5])
    assert set(gpus_of("two")) == {(KEY4, 4), (KEY5, 5)}
    c.put(f"/api/machines/{nid}/gpu-allowlist", json={"keys": [KEY0, KEY4, KEY5]})
    deploy(c, "solo", **GGUF, machine_id=nid, params={"gpus": 1, "share": "exclusive"}, gpu_keys=[KEY4], replicas=2,
           wait=True)
    sweep()
    first, second = rows("solo")
    assert first.node_id is None or second.node_id is None
    waiting = second if second.node_id is None else first
    assert "(its GPU choice: #4 only)" in waiting.reason
    assert all(g["key"] != KEY0 for r in rows("solo") for g in r.gpus or [])


def test_fy_gpuc_009_a_change_sets_or_clears_the_choice(box):
    """FY-GPUC-009: PATCH gpu_keys moves a running replica onto the chosen card (a restart, recorded and audited);
    null goes back to Automatic without a restart; a new machine without a choice clears it; a choice without a
    machine is refused."""
    c, nid = box
    d = deploy(c, "p", **GGUF, machine_id=nid, params={"gpus": 1})["deployment"]
    path = f"/api/deployments/{d['id']}"
    assert gpus_of("p") == [(KEY5, 5)]
    dry = c.patch(path, json={"gpu_keys": [KEY4], "dry_run": True}).json()
    assert dry["changes"] == {"gpu_keys": {"before": [], "after": [KEY4]}} and dry["restart"] == "all"
    assert dry["placement"]["placed"][0]["gpus"] == [4] and stored_keys("p") == []
    r = c.patch(path, json={"gpu_keys": [KEY4]})
    assert r.status_code == 200, r.text
    assert r.json()["deployment"]["gpu_keys"] == [KEY4] and stored_keys("p") == [KEY4]
    sweep()
    assert gpus_of("p") == [(KEY4, 4)]
    events = [e["message"] for e in c.get(path).json()["events"]]
    assert any(m.startswith("Changed by owner: GPU automatic → #4.") for m in events)
    back = c.patch(path, json={"gpu_keys": None}).json()
    assert back["changes"] == {"gpu_keys": {"before": [KEY4], "after": []}} and back["restart"] == "none"
    assert stored_keys("p") == [] and gpus_of("p") == [(KEY4, 4)]
    assert c.patch(path, json={"gpu_keys": [KEY4], "machine_id": None}).json()["detail"]["code"] == \
        "gpu_choice_needs_machine"
    c.patch(path, json={"gpu_keys": [KEY4]})
    other = make_node("other", allowlist=[4], features=MODELS)
    moved = c.patch(path, json={"machine_id": other, "dry_run": True}).json()
    assert moved["changes"]["gpu_keys"] == {"before": [KEY4], "after": []}
    unpinned = c.patch(path, json={"machine_id": None}).json()
    assert unpinned["changes"]["gpu_keys"] == {"before": [KEY4], "after": []} and stored_keys("p") == []


def test_fy_gpuc_010_a_change_keeps_a_card_that_left_but_refuses_a_new_one(box):
    """FY-GPUC-010: a choice that names a card which has left the allowlist since can be sent back unchanged with
    another change (the page says why it waits); a card newly added to the choice must be allowed."""
    c, nid = box
    d = deploy(c, "p", **GGUF, machine_id=nid, params={"gpus": 1}, gpu_keys=[KEY4])["deployment"]
    path = f"/api/deployments/{d['id']}"
    stop(c, d)
    assert c.put(f"/api/machines/{nid}/gpu-allowlist", json={"keys": [KEY5]}).status_code == 200
    r = c.patch(path, json={"gpu_keys": [KEY4], "params": {"context": 2048}})
    assert r.status_code == 200, r.text
    assert stored_keys("p") == [KEY4]
    assert c.patch(path, json={"gpu_keys": [KEY4, KEY0]}).json()["detail"]["code"] == "gpu_not_allowed"
    assert c.patch(path, json={"gpu_keys": [KEY5]}).status_code == 200 and stored_keys("p") == [KEY5]


def _report(nid, accelerators):
    db = new_session()
    try:
        node = db.get(Node, nid)
        store.apply_inventory(db, node, InventoryIn.model_validate({"accelerators": accelerators}))
        db.commit()
    finally:
        db.close()


def test_fy_gpuc_011_a_card_reported_under_a_new_key_keeps_the_choice(box):
    """FY-GPUC-011: an agent that reports a card under a new key and names the old one in detail.aliases (as for the
    allowlist, FY-ALLOW-005): the deployment's choice follows the card."""
    c, nid = box
    deploy(c, "p", **GGUF, machine_id=nid, params={"gpus": 1}, gpu_keys=[KEY4])
    new_key = "nvidia:0000:41:00.0"
    report = copy.deepcopy(fixture("nvidia-a100x8"))
    for a in report["accelerators"]:
        if a["key"] == KEY4:
            a["key"] = new_key
            a["detail"] = {**(a.get("detail") or {}), "aliases": [KEY4]}
    _report(nid, report["accelerators"])
    assert stored_keys("p") == [new_key]


def test_fy_gpuc_012_the_migration_gives_existing_deployments_automatic(box):
    """FY-GPUC-012: a database from before 0029 (a deployment pinned to the machine, no column): the upgrade adds
    deployments.gpu_keys, empty for the existing row; the deployment answers [] and places as before (#5)."""
    from alembic import command
    from sqlalchemy import inspect, text

    from forgeyard.db import get_engine
    from forgeyard.migrate import alembic_config

    c, nid = box
    d = deploy(c, "old", **GGUF, machine_id=nid, params={"gpus": 1})["deployment"]

    def migrate(how, target):
        cfg = alembic_config()
        with get_engine().begin() as conn:
            cfg.attributes["connection"] = conn
            how(cfg, target)

    with server_stopped(c):
        migrate(command.downgrade, "0028_reach_via")
        with get_engine().connect() as conn:
            assert "gpu_keys" not in {col["name"] for col in inspect(conn).get_columns("deployments")}
        migrate(command.upgrade, "0029_gpu_choice")
        with get_engine().connect() as conn:
            assert conn.execute(text("SELECT version_num FROM alembic_version")).scalar() == "0029_gpu_choice"
            assert "gpu_keys" in {col["name"] for col in inspect(conn).get_columns("deployments")}
        assert stored_keys("old") == []
        migrate(command.upgrade, "head")             # the API reads the later columns too (users.pool_operator, 0032)
    assert get(c, d["id"])["gpu_keys"] == []
    stop(c, d)
    assert c.post(f"/api/deployments/{d['id']}/start").status_code == 200
    sweep()
    assert gpus_of("old") == [(KEY5, 5)]
