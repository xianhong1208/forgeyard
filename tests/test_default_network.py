"""1.7.1 (#469): replicas still on the container engine's default network, from the agent's status to Setup health and
the machine's page (FY-ART-046; the agent's side is FY-ART-045 in test_replica_network.py)."""

from tests.machines_helpers import connect, joined
from tests.test_workload_stream import online, recv_type, status
from tests.waits import wait_until
from tests.workload_helpers import container, create_workload

def _finding(owner, node_id: int):
    found = [f for f in owner.get("/api/advisor").json()["findings"]
             if f["id"] == "replicas-default-network" and f["scope"] == f"machine:{node_id}"]
    return found[0] if found else None


def test_fy_art_046_setup_health_names_the_deployments_on_the_default_network_until_they_start_again(owner):
    """FY-ART-046: a status that says `default_network: true` for running replicas gives the machine a warning
    (Setup health and the machine's page) that names their deployments and says to stop and start them. It goes when
    the agent reports them without it (started again, on the replica network) or stopped. An agent that never sends
    the field (older than 1.7.1) gives no warning."""
    j = joined(owner)
    node = j["node_id"]
    with connect(owner, j["credential"]) as ws:
        online(ws)
        recv_type(ws, "desired")
        chat = create_workload(owner, container("chat", machine_id=node))["workload"]
        first = recv_type(ws, "desired")["replicas"][0]["id"]
        create_workload(owner, container("embed", machine_id=node))
        second = next(r["id"] for r in recv_type(ws, "desired")["replicas"] if r["id"] != first)

        # As an older agent reports them: running, nothing about the network.
        ws.send_json(status(first, state="running", container="fy-chat-1"))
        ws.send_json(status(second, state="running", container="fy-embed-1"))
        wait_until(lambda: owner.get(f"/api/workloads/{chat['id']}").json()["workload"]["replica_list"][0]["state"]
                   == "running", "the status to arrive")
        assert _finding(owner, node) is None

        ws.send_json(status(first, state="running", container="fy-chat-1", default_network=True))
        ws.send_json(status(second, state="running", container="fy-embed-1", default_network=True))
        f = wait_until(lambda: _finding(owner, node), "the warning")
        assert f["severity"] == "warning" and "machines" in f["pages"]
        assert "chat, embed run on" in f["detail"] and "Stop, then Start each of them" in f["detail"]

        ws.send_json(status(first, state="starting", container="fy-chat-2"))   # started again, on its network
        f = wait_until(lambda: (g := _finding(owner, node)) and "chat" not in g["detail"] and g, "chat to leave it")
        assert f["detail"].startswith("embed runs on") and "Stop, then Start it:" in f["detail"]

        ws.send_json(status(second, state="stopped", container="fy-embed-1", default_network=True))
        wait_until(lambda: _finding(owner, node) is None, "the warning to go")

