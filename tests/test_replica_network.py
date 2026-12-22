"""1.7 (#461): no replica container on the engine's default network, where every other container on the host could reach
its engine's own port past the key guard. Docker: one shared bridge with inter-container traffic off; Podman: a network
of each replica's own, isolated strictly. Through the fake engine CLI (FY-ART-039..044)."""

import asyncio
import json
import logging
import subprocess

from forgeyard.agent.workloads import plan
from forgeyard.agent.workloads.container import ContainerRuntime
from forgeyard.agent.workloads.records import RecordStore
from forgeyard.agent.workloads.supervisor import Supervisor
from tests.workload_helpers import FakeDocker, container, converge, desired, replica

R1, R2 = "abcdef0123456789", "0123456789abcdef"


def _runtime(tmp_path, fake):
    return ContainerRuntime(RecordStore(tmp_path / "state"), agent_id="agent-1", engine=str(fake.path),
                            cdi=lambda: False)


def _network_of(run: list[str]) -> list[str]:
    return [run[i + 1] for i, a in enumerate(run) if a == "--network" or a.startswith("--network=")]


def _start(tmp_path, rt, *rids, until=lambda rec: rec.state == "running"):
    sup = Supervisor(tmp_path / "state", {"container": rt}, tick=0.05, bind_address="127.0.0.1",
                     port_range=(32000, 32010))

    async def scenario():
        sup.set_desired(desired(*(replica(rid, container()) for rid in rids)))
        await converge(sup, lambda s: all(rid in s.records and until(s.records[rid]) for rid in rids))

    asyncio.run(scenario())
    return sup


def _remove_all(sup):
    async def scenario():
        sup.set_desired(desired())
        await converge(sup, lambda s: not s.records)

    asyncio.run(scenario())


def test_fy_art_039_docker_replicas_share_one_bridge_where_they_cannot_reach_each_other(tmp_path):
    """FY-ART-039: on Docker every replica container joins `forgeyard-replicas`, never the default bridge; the agent
    makes that network once, with inter-container traffic off, and keeps it after the replicas are gone. The ports
    are published as before."""
    fake = FakeDocker(tmp_path / "bin")
    sup = _start(tmp_path, _runtime(tmp_path, fake), R1, R2)

    runs = fake.runs()
    assert len(runs) == 2 and all(_network_of(run) == ["forgeyard-replicas"] for run in runs)
    assert all(run[run.index("-p") + 1].startswith("127.0.0.1:") for run in runs)
    creates = [c for c in fake.calls() if c[:2] == ["network", "create"]]
    assert len(creates) == 1
    nets = fake.networks()
    assert set(nets) == {"forgeyard-replicas"}
    assert nets["forgeyard-replicas"]["options"] == {"com.docker.network.bridge.enable_icc": "false"}

    _remove_all(sup)
    assert fake.state() == {} and set(fake.networks()) == {"forgeyard-replicas"}


def test_fy_art_040_docker_network_of_that_name_that_lets_containers_talk_is_never_used(tmp_path):
    """FY-ART-040: a `forgeyard-replicas` network someone else made, with inter-container traffic on, is not joined:
    the replica does not start, and its reason says how to fix it. Nothing is run."""
    fake = FakeDocker(tmp_path / "bin")
    fake.add_network("forgeyard-replicas")
    sup = _start(tmp_path, _runtime(tmp_path, fake), R1, until=lambda rec: rec.state in ("backoff", "failed"))

    rec = sup.records[R1]
    assert "forgeyard-replicas" in rec.reason and "network rm forgeyard-replicas" in rec.reason
    assert fake.runs() == []


def test_fy_art_041_podman_replicas_get_networks_of_their_own(tmp_path):
    """FY-ART-041: on Podman each replica container joins a network of its own (named as the container), isolated
    strictly from every other network and labelled with the agent; removing the replica removes its network."""
    fake = FakeDocker(tmp_path / "bin", name="podman")
    sup = _start(tmp_path, _runtime(tmp_path, fake), R1, R2)

    names = {sup.records[rid].container for rid in (R1, R2)}
    assert {tuple(_network_of(run)) for run in fake.runs()} == {(n,) for n in names}
    nets = fake.networks()
    assert set(nets) == names
    for n in names:
        assert nets[n]["options"] == {"isolate": "strict"} and nets[n]["labels"]["forgeyard.agent"] == "agent-1"

    _remove_all(sup)
    assert fake.state() == {} and fake.networks() == {}


def test_fy_art_042_podman_that_cannot_isolate_a_network_starts_nothing(tmp_path):
    """FY-ART-042: a Podman whose netavark predates isolate=strict: the replica does not start (it would share a
    network others reach), and the reason names the version needed. A network of the replica's network name that is
    not isolated is not joined either."""
    fake = FakeDocker(tmp_path / "bin", name="podman")
    fake.old_netavark()
    sup = _start(tmp_path, _runtime(tmp_path, fake), R1, until=lambda rec: rec.state in ("backoff", "failed"))

    assert "Podman 4.6" in sup.records[R1].reason and fake.runs() == []

    other = FakeDocker(tmp_path / "bin2", name="podman")
    other.add_network(plan.container_name("box", R1))  # someone's, not isolated, with the replica's network name
    sup = _start(tmp_path / "second", _runtime(tmp_path / "second", other), R1,
                 until=lambda rec: rec.state in ("backoff", "failed"))
    assert "is not isolated" in sup.records[R1].reason and other.runs() == []


def _old_agent_container(fake, rid: str) -> str:
    """A container as an agent before 1.7 started it: no --network (the engine's default)."""
    name = plan.container_name("box", rid)
    ports = [{"name": "http", "port": 8000, "host_port": 32000, "address": "127.0.0.1"}]
    subprocess.run([str(fake.path), "run", "-d", "--name", name, "--label", "forgeyard.agent=agent-1",
                    "--label", f"forgeyard.replica={rid}", "--label", "forgeyard.generation=1",
                    "--label", "forgeyard.workload=box", "--label", f"forgeyard.ports={json.dumps(ports)}",
                    "python:3.13-slim"], check=True, capture_output=True)
    return name


def test_fy_art_043_a_container_from_an_older_agent_is_adopted_and_reported_not_restarted(tmp_path, caplog):
    """FY-ART-043: after the agent update, a replica an older agent started on the default network keeps running
    (adopted, not started again: a model would be down while it loads), and the agent logs that other containers
    can reach it until it restarts. A replica on its own network is adopted without that warning."""
    fake = FakeDocker(tmp_path / "bin")
    old = _old_agent_container(fake, R1)
    rt = _runtime(tmp_path, fake)
    assert rt.owned()[R1]["isolated"] is False

    sup = Supervisor(tmp_path / "state", {"container": rt}, tick=0.05, bind_address="127.0.0.1",
                     port_range=(32000, 32010))

    async def scenario():
        await sup.adopt()
        sup.set_desired(desired(replica(R1, container())))
        await converge(sup, lambda s: R1 in s.records and s.records[R1].state == "running")

    with caplog.at_level(logging.WARNING, logger="forgeyard"):
        asyncio.run(scenario())
    assert sup.records[R1].container == old and len(fake.state()) == 1 and len(fake.runs()) == 1  # the old agent's
    warned = [r.getMessage() for r in caplog.records if r.levelno == logging.WARNING]
    assert any(old in m and "default network" in m for m in warned)

    fresh = FakeDocker(tmp_path / "bin2")
    _start(tmp_path / "second", _runtime(tmp_path / "second", fresh), R2)
    assert all(o["isolated"] is True for o in _runtime(tmp_path / "second", fresh).owned().values())


def test_fy_art_044_podman_networks_left_by_an_agent_that_stopped_half_way_are_removed(tmp_path):
    """FY-ART-044: an agent that stopped between making a replica's network and starting its container leaves the
    network behind; the next agent removes it when it looks for what it owns. The networks of its running
    containers, and networks of other agents or of nobody, stay."""
    fake = FakeDocker(tmp_path / "bin", name="podman")
    _start(tmp_path, _runtime(tmp_path, fake), R1)
    running = plan.container_name("box", R1)
    fake.add_network("fy-box-leftover00000", {"isolate": "strict"}, {"forgeyard.agent": "agent-1"})
    fake.add_network("fy-box-elsewhere0000", {"isolate": "strict"}, {"forgeyard.agent": "agent-2"})
    fake.add_network("someones-own")

    owned = _runtime(tmp_path, fake).owned()

    assert set(owned) == {R1} and owned[R1]["isolated"] is True
    assert set(fake.networks()) == {running, "fy-box-elsewhere0000", "someones-own"}


def _entry(report, rid):
    return next(e for e in report["replicas"] if e["id"] == rid)


def test_fy_art_045_a_replica_on_the_default_network_is_reported_until_its_container_starts_again(tmp_path):
    """FY-ART-045 (1.7.1, #469): the status of a replica whose container an older agent started on the default network
    says `default_network: true`, adopted when the desired list arrives, and again by an agent restarted after that
    from records an agent before 1.7.1 wrote. What the agent finds decides, not what its records say. Once its container starts again, now on the replica network, the status no longer says so.
    A replica this agent started never says so."""
    fake = FakeDocker(tmp_path / "bin")
    old = _old_agent_container(fake, R1)
    state = tmp_path / "state"

    async def adopted_on_arrival():
        sup = Supervisor(state, {"container": _runtime(tmp_path, fake)}, tick=0.05, bind_address="127.0.0.1",
                         port_range=(32000, 32010))
        await sup.adopt()
        sup.set_desired(desired(replica(R1, container()), replica(R2, container(name="other"))))
        await converge(sup, lambda s: all(r in s.records and s.records[r].state == "running" for r in (R1, R2)))
        report = sup.take_report()
        await sup.close()
        return _entry(report, R1), _entry(report, R2)

    first, other = asyncio.run(adopted_on_arrival())
    assert first["container"] == old and first.get("default_network") is True
    assert "default_network" not in other
    record = state / "replicas" / f"{R1}.json"  # as an agent before 1.7.1 wrote it: no such field
    record.write_text(json.dumps({k: v for k, v in json.loads(record.read_text()).items() if k != "default_network"}))
    stale = state / "replicas" / f"{R2}.json"  # says so, but its container is on the replica network
    stale.write_text(json.dumps({**json.loads(stale.read_text()), "default_network": True}))

    async def agent_restarted():
        sup = Supervisor(state, {"container": _runtime(tmp_path, fake)}, tick=0.05, bind_address="127.0.0.1",
                         port_range=(32000, 32010))
        await sup.adopt()
        sup.set_desired(desired(replica(R1, container()), replica(R2, container(name="other"))))
        await converge(sup, lambda s: s.records[R1].state == "running")
        report = sup.take_report()
        adopted, isolated = _entry(report, R1), _entry(report, R2)
        fake.set(old, status="exited", exit_code=1)  # it crashes: the agent starts it again
        await converge(sup, lambda s: s.records[R1].state in ("backoff", "exited"))
        sup.records[R1].next_start_at = 0
        await converge(sup, lambda s: s.records[R1].state == "running")
        restarted = _entry(sup.take_report(), R1)
        await sup.close()
        return adopted, isolated, restarted

    adopted, isolated, restarted = asyncio.run(agent_restarted())
    assert adopted["container"] == old and adopted.get("default_network") is True
    assert "default_network" not in isolated
    assert "default_network" not in restarted
    assert _network_of(fake.runs()[-1]) == [plan.REPLICA_NETWORK]
