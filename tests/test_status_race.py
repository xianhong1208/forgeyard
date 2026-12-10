"""An agent's status report that races a deletion (FY-WL-011, FY-WL-012). 2026-12-09, the 1.6.7 regression: a
deployment was deleted while its machine's report of the stopped replica was being applied; the server refused the
report (AttributeError) and closed the agent's connection with 4003 bad_message, so the machine was offline for 2 s."""

import logging

from sqlalchemy import select

from forgeyard.db import Replica, Workload, new_session
from forgeyard.machines import agent_api
from forgeyard.machines.messages import StatusIn
from forgeyard.models import prefetch
from tests.workload_helpers import PROCESS_OK, create_workload, make_node, service


def _delete_workload(wid: int) -> None:
    """What DELETE /api/deployments/{id} does to the workload, in its own session and committed."""
    other = new_session()
    try:
        other.delete(other.get(Workload, wid))
        other.commit()
    finally:
        other.close()


def test_fy_wl_011_a_report_that_races_the_deletion_of_its_workload_is_applied(owner, monkeypatch):
    """FY-WL-011: the workload is deleted (in another session) after the report's replicas were read and before
    they are updated. The report is applied without an error (the deleted replica is skipped), the machine's
    connection is not closed, and the workload stays deleted."""
    node_id = make_node("box", runtime_info=PROCESS_OK)
    w = create_workload(owner, service("racy"))["workload"]
    db = new_session()
    try:
        r = db.scalars(select(Replica).where(Replica.workload_id == w["id"])).one()
        uid, generation = r.uid, r.generation
    finally:
        db.close()
    real = prefetch.apply_status
    raced = []

    def apply_status_then_delete(db, node, downloads):
        # Runs inside wstate.apply_status, after it read the machine's replicas: the deletion lands right there.
        if not raced:
            raced.append(True)
            _delete_workload(w["id"])
        return real(db, node, downloads)

    monkeypatch.setattr(prefetch, "apply_status", apply_status_then_delete)
    msg = StatusIn.model_validate({"v": 1, "type": "status", "replicas": [
        {"id": uid, "generation": generation, "state": "stopped", "final": True}]})
    db = new_session()
    try:
        assert agent_api._status(db, node_id, msg) is not None   # applied; None would mean "revoked"
    finally:
        db.close()
    assert raced
    db = new_session()
    try:
        assert db.get(Workload, w["id"]) is None
        assert db.scalars(select(Replica).where(Replica.uid == uid)).first() is None
    finally:
        db.close()


def test_fy_wl_012_a_refused_message_closes_with_4003_and_the_server_logs_why(owner, caplog):
    """FY-WL-012: a message the server refuses closes the agent's connection with 4003 bad_message, and the
    server's log names the message type and the cause (the refusal at 17:58 left no line in the server's log).
    Also for text that is not a JSON object, where the message has no type yet."""
    from tests.test_agent_stream import _online, connect, expect_close, joined

    j = joined(owner)
    for send, kind, cause in ((lambda ws: ws.send_json({"v": 1, "type": "inventory", "inventory": "launch_missiles"}),
                               "'inventory'", "ValidationError"),
                              (lambda ws: ws.send_text("not json"), "'None'", "JSONDecodeError"),
                              (lambda ws: ws.send_text("[1, 2]"), "'None'", "AttributeError")):
        caplog.clear()
        with caplog.at_level(logging.WARNING, logger="forgeyard.machines"):
            with connect(owner, j["credential"]) as ws:
                _online(ws)
                send(ws)
                assert ws.receive_json()["code"] == "bad_message"
                assert expect_close(ws) == 4003
        lines = [r.getMessage() for r in caplog.records if "bad_message" in r.getMessage()]
        assert len(lines) == 1 and kind in lines[0] and cause in lines[0], (cause, caplog.text[-600:])
