"""Usage per deployment (1.7.0, #458): two local deployments under one served name keep their own usage rows, rows
without a deployment stay one row per slot, and migration 0030 keeps stored rows as they were (FY-USE-*)."""

import pytest
from alembic import command
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from forgeyard.db import get_engine, new_session
from forgeyard.gateway.usage import Recorder
from forgeyard.migrate import alembic_config, upgrade
from tests.conftest import server_stopped
from tests.cloud_helpers import deployment_id, set_tiers
from tests.gateway_helpers import FakeEngine, make_ready, set_state
from tests.test_gateway import KEYS, chat, gw  # noqa: F401  (the fixture)
from tests.test_scheduler import deploy
from tests.workload_helpers import make_node

DAY = "2025-11-10"
T0 = 1_762_732_800.0  # 2025-11-10 00:00 UTC


def usage_of(c, dep_id: int) -> dict:
    return c.get(f"/api/deployments/{dep_id}").json()["deployment"]["usage"]["total"]


def test_fy_use_012_two_deployments_under_one_served_name_keep_their_own_tokens(gw):  # noqa: F811
    """FY-USE-012 (#458): one key calls served name `chat` on one day; first the route sends it to deployment `chat`,
    then (its first tier not ready) to deployment `chat2`, the route's second tier. Each deployment's page shows the requests and tokens it answered (before the fix, both
    landed in one row on the later deployment); the Usage page still counts all three under `chat`."""
    node = make_node("cpu-c", features=KEYS)
    big = FakeEngine("c2", "secret-c2", usage={"prompt_tokens": 10_000, "completion_tokens": 1_000,
                                               "total_tokens": 11_000})
    try:
        deploy(gw.owner, "chat2", "qwen3-1.7b-gguf", "llama-cpp", params={"gpus": 0, "threads": 2}, wait=True)
        make_ready("chat2", [(node, big.port, big.secret)])
        first, second = deployment_id(gw.owner, "chat"), deployment_id(gw.owner, "chat2")
        set_tiers(gw.owner, "chat", [[("local", first)], [("local", second)]])
        for _ in range(2):
            r = chat(gw.api)
            assert r.status_code == 200 and r.headers["x-forgeyard-target"].startswith("local:chat#")
        for ordinal in (0, 1):  # the first tier is not ready: the request moves on to `chat2`
            set_state("chat", ordinal, "starting", "loading")
        r = chat(gw.api)
        assert r.status_code == 200 and r.headers["x-forgeyard-target"].startswith("local:chat2#")

        a, b = usage_of(gw.owner, first), usage_of(gw.owner, second)
        assert (a["requests"], a["prompt_tokens"], a["completion_tokens"]) == (2, 20, 40)
        assert (b["requests"], b["prompt_tokens"], b["completion_tokens"]) == (1, 10_000, 1_000)
        by_model = {r["name"]: r for r in gw.owner.get("/api/usage?everyone=true&group=model").json()["rows"]}
        assert by_model["chat"]["requests"] == 3 and by_model["chat"]["prompt_tokens"] == 10_020
    finally:
        big.close()


def rows(where: str = "") -> list[tuple]:
    with get_engine().connect() as conn:
        return [tuple(r) for r in conn.execute(text(
            "SELECT model, target, deployment_id, requests, prompt_tokens, completion_tokens FROM usage_daily "
            f"{where} ORDER BY model, target, coalesce(deployment_id, 0)")).all()]


def test_fy_use_013_rows_without_a_deployment_stay_one_row_per_slot(client):
    """FY-USE-013 (#458): what has no deployment (a cloud target, a request refused before a deployment was chosen)
    adds to one row per slot over several writes, apart from the rows of deployments in the same slot; the usage
    observer gets each row's own deployment."""
    from forgeyard import extensions

    seen: list[dict] = []
    extensions.registry.usage_observers.append(seen.extend)
    try:
        rec = Recorder(clock=lambda: T0)
        for _ in range(2):
            rec.record(source="api", key_id=1, user_id=1, username="owner", model="chat", deployment_id=1, status=200,
                       latency_ms=5, prompt_tokens=100, completion_tokens=10)
            rec.record(source="api", key_id=1, user_id=1, username="owner", model="chat", deployment_id=2, status=200,
                       latency_ms=5, prompt_tokens=1, completion_tokens=1)
            rec.record(source="api", key_id=1, user_id=1, username="owner", model="chat", deployment_id=None,
                       status=429, latency_ms=1, limited=True)
            rec.record(source="api", key_id=1, user_id=1, username="owner", model="chat", deployment_id=None,
                       status=200, latency_ms=5, prompt_tokens=7, completion_tokens=3, target="pm:9")
            assert rec.flush() == 4
    finally:
        extensions.registry.usage_observers.remove(seen.extend)
    assert rows() == [("chat", "local", None, 2, 0, 0), ("chat", "local", 1, 2, 200, 20), ("chat", "local", 2, 2, 2, 2),
                      ("chat", "pm:9", None, 2, 14, 6)]
    assert sorted((r["target"], r["deployment_id"] or 0, r["prompt_tokens"]) for r in seen[:4]) == [
        ("local", 0, 0), ("local", 1, 100), ("local", 2, 1), ("pm:9", 0, 7)]


def migrate(how, target: str) -> None:
    cfg = alembic_config()
    with get_engine().begin() as conn:
        cfg.attributes["connection"] = conn
        how(cfg, target)


def insert(conn, deployment, prompt: int, buckets: list, model: str = "chat", requests: int = 1) -> None:
    conn.execute(text(
        "INSERT INTO usage_daily (day, source, key_id, user_id, username, model, target, deployment_id, requests, "
        "errors, limited, prompt_tokens, completion_tokens, latency_ms_sum, latency_buckets) VALUES "
        "(:day, 'api', 1, 1, 'owner', :model, 'local', :dep, :req, 0, 0, :p, 1, 10, :b)"),
        {"day": DAY, "model": model, "dep": deployment, "req": requests, "p": prompt, "b": str(buckets)})


def test_fy_use_014_the_migration_keeps_stored_rows_and_the_new_slot_holds(client):
    """FY-USE-014 (#458): a database at 0029 with usage rows (one per old slot, with and without a deployment) comes
    out of 0030 with the same rows and values. Then a second deployment in a slot gets its own row, while a second row
    for the same deployment, or a second one without a deployment, is refused. Going back to 0029 merges a slot's rows
    into one (counts and latency buckets added, the newest row's deployment kept)."""
    with server_stopped(client):
        migrate(command.downgrade, "0029_gpu_choice")
        with get_engine().begin() as conn:
            insert(conn, 3, 1000, [1, 0, 2])
            insert(conn, None, 0, [1], model="gone")
        before = rows()
        upgrade()
    with get_engine().connect() as conn:
        assert conn.execute(text("SELECT version_num FROM alembic_version")).scalar() == "0036_training"
    assert rows() == before == [("chat", "local", 3, 1, 1000, 1), ("gone", "local", None, 1, 0, 1)]

    with get_engine().begin() as conn:
        insert(conn, 4, 10, [0, 1], requests=2)
    for dep, model in ((3, "chat"), (None, "gone")):
        with pytest.raises(IntegrityError):
            with get_engine().begin() as conn:
                insert(conn, dep, 5, [1], model=model)

    with server_stopped(client):
        migrate(command.downgrade, "0029_gpu_choice")
        assert rows() == [("chat", "local", 4, 3, 1010, 2), ("gone", "local", None, 1, 0, 1)]
        db = new_session()
        try:
            assert db.execute(text("SELECT latency_buckets FROM usage_daily WHERE model = 'chat'")).scalar() in (
                [1, 1, 2], "[1, 1, 2]")
        finally:
            db.close()
        upgrade()
