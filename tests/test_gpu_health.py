"""GPU health (1.6.9, #191; FY-GHE-*): the agent reads uncorrectable ECC errors, row remapping and Xid errors with each
heartbeat, the server keeps them on the card (`detail.health`), and the alerts gpu.ecc and gpu.xid read them there
(their alert tests are FY-NTE-030 and FY-NTE-031)."""

from __future__ import annotations

import time
from datetime import datetime, timedelta, timezone

import pytest
from pydantic import ValidationError

from forgeyard.agent.inventory.amd import AmdCollector, ras_uncorrected
from forgeyard.agent.inventory.nvidia import NvidiaCollector
from forgeyard.machines.messages import MetricIn
from forgeyard.machines.store import card_health
from tests.fakes import FakeAmdsmi, FakeNvml, load
from tests.machines_helpers import connect, hello, joined, machine
from tests.test_collectors import no_tools

T0 = datetime(2026, 12, 1, 12, 0, tzinfo=timezone.utc)


# ------------------------------------------------------------------ the agent
def test_fy_ghe_001_nvml_health_and_xids_per_card():
    """FY-GHE-001: the ECC count and row remapping of each card that reports them, and the Xid errors raised since
    the last heartbeat on the card that raised them, each read once; a card without them sends none."""
    data = load("nvml_a100x8.json")
    data["devices"][0].update(ecc_uncorrected=3, rows=[0, 1, True, False])
    data["devices"][1].update(ecc_uncorrected=0, rows=[0, 0, False, True])
    data["events"] = [(0, 79), (99, 79), (2, 48), (0, 13)]   # 99: a device it cannot name, dropped
    nv = FakeNvml(data)
    c = NvidiaCollector(nvml=nv)
    c.inventory()
    assert nv.registered == list(range(8)) and nv.event_sets == 1
    m = c.metrics()
    assert (m[0]["ecc_uncorrected"], m[0]["rows_pending"], m[0]["rows_failed"], m[0]["xid"]) == (3, True, False, [79, 13])
    assert (m[1]["ecc_uncorrected"], m[1]["rows_pending"], m[1]["rows_failed"]) == (0, False, True) and "xid" not in m[1]
    assert m[2]["xid"] == [48] and not {"ecc_uncorrected", "rows_pending", "rows_failed"} & set(m[2])
    assert all("xid" not in x for x in c.metrics())   # drained: the next heartbeat sends none
    c.inventory()                                     # a new inventory registers again, without leaking a set
    assert nv.event_sets == 1
    c.close()
    assert nv.event_sets == 0


def test_fy_ghe_002_nvml_without_the_event_api():
    """FY-GHE-002: an old driver (no Xid event type) or cards that refuse events: no Xid report, ECC still read, no
    event set left behind."""
    data = load("nvml_a100x8.json")
    data["devices"][0]["ecc_uncorrected"] = 2
    nv = FakeNvml(data)
    c = NvidiaCollector(nvml=nv)
    c.inventory()
    assert nv.event_sets == 0 and c.metrics()[0]["ecc_uncorrected"] == 2
    data = load("nvml_a100x8.json")
    data["events"] = [(0, 79)]
    for d in data["devices"]:
        d["no_events"] = True
    nv = FakeNvml(data)
    c = NvidiaCollector(nvml=nv)
    c.inventory()
    assert nv.event_sets == 0 and all("xid" not in x for x in c.metrics())


def test_fy_ghe_003_amd_ras_counter(tmp_path):
    """FY-GHE-003: the uncorrectable count from the amdgpu RAS file of the card's PCI address; none without the file
    (a card or kernel without RAS) or with a line it cannot read."""
    ras = tmp_path / "0000:03:00.0" / "ras"
    ras.mkdir(parents=True)
    (ras / "umc_err_count").write_text("ce: 15\nue: 2\n")
    assert ras_uncorrected("0000:03:00.0", tmp_path) == 2
    assert ras_uncorrected("0000:83:00.0", tmp_path) is None and ras_uncorrected(None, tmp_path) is None
    c = AmdCollector(amdsmi=FakeAmdsmi(load("amdsmi_gfx1100x2.json")), pci_root=tmp_path, **no_tools())
    c.inventory()
    a, b = c.metrics()
    assert a["ecc_uncorrected"] == 2 and "ecc_uncorrected" not in b
    (ras / "umc_err_count").write_text("ue: n/a\n")
    assert ras_uncorrected("0000:03:00.0", tmp_path) is None


# ------------------------------------------------------------------ the server
def _m(**fields) -> MetricIn:
    return MetricIn(key="nvidia:x", **fields)


def test_fy_ghe_004_card_health_keeps_the_last_reading_and_a_weeks_xids():
    """FY-GHE-004: a heartbeat without a reading keeps the last one; Xid errors older than 7 days drop off, at most
    the newest 20 stay; an agent that reports nothing (older than 1.6.9) leaves no health at all."""
    assert card_health(None, _m(vram_free=1), T0) is None
    h = card_health(None, _m(ecc_uncorrected=4, rows_pending=True, xid=[79]), T0)
    assert h == {"ecc_uncorrected": 4, "rows_pending": True, "xid": [{"xid": 79, "at": T0.isoformat()}]}
    h = card_health(h, _m(ecc_uncorrected=0), T0 + timedelta(days=6))
    assert h["ecc_uncorrected"] == 0 and h["rows_pending"] is True and len(h["xid"]) == 1
    h = card_health(h, _m(), T0 + timedelta(days=7, seconds=1))
    assert h["xid"] == []
    h = card_health(h, _m(xid=list(range(1, 26))), T0 + timedelta(days=8))
    assert [x["xid"] for x in h["xid"]] == list(range(6, 26))
    for bad in ({"xid": [0]}, {"xid": list(range(1, 34))}, {"ecc_uncorrected": -1}):
        with pytest.raises(ValidationError):
            _m(**bad)


def test_fy_ghe_005_heartbeat_health_survives_an_inventory(owner):
    """FY-GHE-005: over the agent socket: health from a heartbeat shows on the card in /api/machines and stays when
    the agent sends a new inventory (which replaces the rest of the card's detail)."""
    j = joined(owner)
    with connect(owner, j["credential"]) as ws:
        msg = hello()
        ws.send_json(msg)
        assert ws.receive_json()["type"] == "welcome"
        key = machine(owner, j["node_id"])["accelerators"][0]["key"]
        ws.send_json({"v": 1, "type": "heartbeat", "seq": 1,
                      "metrics": [{"key": key, "ecc_uncorrected": 5, "rows_failed": True, "xid": [94]}]})
        for _ in range(100):
            health = machine(owner, j["node_id"])["accelerators"][0]["detail"].get("health")
            if health:
                break
            time.sleep(0.05)
        assert health["ecc_uncorrected"] == 5 and health["rows_failed"] is True
        assert [x["xid"] for x in health["xid"]] == [94]
        ws.send_json({"v": 1, "type": "inventory", "inventory": msg["inventory"]})
        ws.send_json({"v": 1, "type": "heartbeat", "seq": 2, "metrics": [{"key": key, "temperature": 61}]})
        for _ in range(100):
            card = machine(owner, j["node_id"])["accelerators"][0]
            if card["temperature"] == 61:
                break
            time.sleep(0.05)
        assert card["detail"]["health"] == health and card["detail"]["pci_bus_id"]
