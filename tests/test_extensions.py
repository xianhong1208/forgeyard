"""The extension interface (1.6.1, #190; forgeyard/extensions.py), through the sample extension in
tests/fixtures/ext_sample loaded from a real entry point object: without an extension nothing changes (the community
edition); with one, its route answers, its migration branch runs, a placement it refuses is refused with its code at
deploy, edit and engine trials and waits with its reason at start, wake and scale-up, machines it leaves out are
not used, a gateway request it refuses gets its status and code before the rate limits (chat and video), its usage
observer gets what was written, its finding shows in Setup health, and /api/info names the edition and features. One
built for another version stops the start; a hook that raises allows (FY-EXT-*)."""

from __future__ import annotations

import logging
from datetime import timedelta
from importlib.metadata import EntryPoint
from types import SimpleNamespace

import pytest
from sqlalchemy import inspect, text

from sqlalchemy import select

from forgeyard import __version__, audit, exports, extensions
from forgeyard.db import AuditEvent, RequestLog, ServerSetting, as_utc, get_engine, new_session, utcnow
from forgeyard.gateway import requestlog
from forgeyard.gateway.usage import recorder
from forgeyard.machines.hub import hub
from forgeyard.workloads import placement
from tests.conftest import OWNER, SETUP_TOKEN, make_client, server_stopped
from tests.fixtures import ext_sample
from tests.gateway_helpers import api_client, new_key
from tests.test_autoscale import Run, auto, no_background_scaler  # noqa: F401  (the fixture)
from tests.test_deploy_edit import CPU_BODY, cpu_row, ready, rows, set_replica, sweep
from tests.test_gateway import chat, err, gw  # noqa: F401  (the fixture)
from tests.test_placement_fetch import DNS, report, set_node
from tests.test_scheduler import MODELS, deploy, seed_catalog
from tests.test_video_generation import make, vid  # noqa: F401  (the fixture)
from tests.test_wake import _api, sleepy
from tests.waits import wait_until
from tests.workload_helpers import make_node

GIB = 1024**3
SAMPLE = EntryPoint("sample", "tests.fixtures.ext_sample:extension", extensions.GROUP)
COMMUNITY_HEAD = "0036_training"
COMMUNITY_TABLE = "node_teams"        # made by the community head


@pytest.fixture()
def sample(monkeypatch):
    """The sample extension is installed (list it before the client fixtures: the app loads it when made)."""
    monkeypatch.setattr(extensions, "discover", lambda: [SAMPLE])
    ext_sample.reset()
    yield ext_sample
    ext_sample.reset()


@pytest.fixture()
def no_extension(monkeypatch):
    """Nothing installed, whatever this environment has (an extension's own CI runs this suite with it installed;
    list it before the client fixtures)."""
    monkeypatch.setattr(extensions, "discover", lambda: [])


@pytest.fixture()
def cpus(owner):
    """Two CPU machines; cpu-a has much more free RAM, so binpack prefers cpu-b."""
    seed_catalog()
    a = make_node("cpu-a", features=MODELS)
    b = make_node("cpu-b", features=MODELS)
    cpu_row(a, vram_free=100 * GIB)
    cpu_row(b, vram_free=20 * GIB)
    return owner, a, b


def heads() -> set[str]:
    with get_engine().connect() as conn:
        return {r[0] for r in conn.execute(text("SELECT version_num FROM alembic_version"))}


def events(c, dep_id: int) -> list[str]:
    return [e["message"] for e in c.get(f"/api/deployments/{dep_id}").json()["events"]]


# ------------------------------------------------------------------ without an extension
def test_fy_ext_001_without_an_extension_the_community_edition(no_extension, owner):
    """FY-EXT-001: nothing installed: /api/info says community with no features (signed in only), Setup health lists
    no extension, no extension route, one migration head (the community's)."""
    info = owner.get("/api/info").json()
    assert "build" in info      # the built console's id (1.6.4; FY-HB-009), or None without a built console
    info.pop("build")
    assert info.pop("notify_sending") is True   # FORGEYARD_NOTIFY (1.6.4; FY-NOFF-003)
    assert info.pop("outbound_held") is False   # a restored copy (1.7.0; FY-BAK-006)
    assert info == {"version": __version__, "edition": "community", "features": [], "audit_actions": []}
    assert owner.get("/api/advisor").json()["extensions"] == []
    r = owner.get("/api/ext/sample/ping")
    assert r.status_code == 404 and r.json()["detail"]["code"] == "not_found"
    assert heads() == {COMMUNITY_HEAD}
    assert not inspect(get_engine()).has_table("ext_sample_notes")
    with make_client() as anon:
        assert anon.get("/api/info").status_code == 401


# ------------------------------------------------------------------ loading
def test_fy_ext_002_loaded_from_its_entry_point(sample, caplog):
    """FY-EXT-002: the entry point's callable gives the extension; the log names it; its route answers after the
    community's; /api/info names the edition, its features and audit prefixes; Setup health lists it with its
    finding."""
    with caplog.at_level(logging.INFO, logger="forgeyard"):
        with make_client() as c:
            assert "extension loaded: sample 0.1.0" in caplog.messages
            r = c.post("/api/auth/setup", json={"setup_token": SETUP_TOKEN, "username": OWNER[0],
                                                "password": OWNER[1]})
            assert r.status_code == 200, r.text
            assert c.get("/api/ext/sample/ping").json() == {"ok": True, "from": "sample"}
            info = c.get("/api/info").json()
            info.pop("build")
            info.pop("notify_sending")
            info.pop("outbound_held")
            assert info == {"version": __version__, "edition": "enterprise", "features": ["sample"],
                            "audit_actions": ["sample."]}
            report = c.get("/api/advisor").json()
            assert report["extensions"] == [{"name": "sample", "version": "0.1.0"}]
            assert [f for f in report["findings"] if f["id"] == "sample-extension"][0]["severity"] == "info"


class _Old(ext_sample.SampleExtension):
    requires = "1.0.0"


class _Broken:   # no register()
    name = "broken"
    version = "0.1.0"
    requires = __version__


def test_fy_ext_003_built_for_another_version_stops_the_start(monkeypatch, caplog):
    """FY-EXT-003: an extension built for another Forgeyard version, or without the interface's attributes, stops the
    start with a clear message (the CLI exits 2 before serving)."""
    from forgeyard import cli

    monkeypatch.setattr(ext_sample, "old", lambda: _Old(), raising=False)
    monkeypatch.setattr(extensions, "discover",
                        lambda: [EntryPoint("sample", "tests.fixtures.ext_sample:old", extensions.GROUP)])
    with pytest.raises(extensions.ExtensionError) as e:
        make_client()
    assert str(e.value) == (f"The extension sample 0.1.0 was built for Forgeyard 1.0.0, and this server is Forgeyard "
                            f"{__version__}. Install the sample release built for {__version__}, or remove it.")
    monkeypatch.setattr("uvicorn.Server.run", lambda self: pytest.fail("the server must not start"))
    with caplog.at_level(logging.ERROR, logger="forgeyard"):
        assert cli._serve() == 2
    assert str(e.value) in caplog.messages
    monkeypatch.setattr(ext_sample, "broken", _Broken(), raising=False)
    monkeypatch.setattr(extensions, "discover",
                        lambda: [EntryPoint("broken", "tests.fixtures.ext_sample:broken", extensions.GROUP)])
    with pytest.raises(extensions.ExtensionError, match="has no 'register'"):
        make_client()


def test_fy_ext_004_its_migrations_are_a_branch_of_their_own(sample):
    """FY-EXT-004: its migration ran at startup (its table exists) after the community migration it depends on
    (Alembic keeps the one head that implies both); down to base and up again ("upgrade heads") brings both back."""
    from alembic import command

    from forgeyard.migrate import alembic_config, upgrade

    with make_client() as c:
        assert heads() == {"ext_sample_0001"}
        assert inspect(get_engine()).has_table("ext_sample_notes") and inspect(get_engine()).has_table(COMMUNITY_TABLE)
        with server_stopped(c):
            cfg = alembic_config()
            with get_engine().begin() as conn:
                cfg.attributes["connection"] = conn
                command.downgrade(cfg, "base")
            assert not inspect(get_engine()).has_table("ext_sample_notes")
            assert not inspect(get_engine()).has_table(COMMUNITY_TABLE)
            upgrade()
        assert heads() == {"ext_sample_0001"}
        assert inspect(get_engine()).has_table("ext_sample_notes") and inspect(get_engine()).has_table(COMMUNITY_TABLE)


# ------------------------------------------------------------------ placement
def test_fy_ext_005_a_refused_placement_at_deploy_estimate_and_edit(sample, cpus):
    """FY-EXT-005: a deployment the extension refuses: deploy answers 409 with the extension's code and text (not
    does_not_fit), the estimate does not fit and says so, a replica added by an edit is refused the same way; other
    deployments are not touched."""
    c, a, b = cpus
    sample.REFUSE_PLACEMENT.add("chat")
    r = c.post("/api/deployments", json={"name": "chat", **CPU_BODY})
    assert r.status_code == 409, r.text
    assert r.json()["detail"]["code"] == "sample_quota"
    assert r.json()["detail"]["message"] == "The sample extension's quota allows no more replicas of chat."
    est = c.post("/api/deployments/estimate", json={"name": "chat", **CPU_BODY}).json()["placement"]
    assert not est["fits"] and est["refused"] == {"code": "sample_quota", "message": r.json()["detail"]["message"]}
    other = deploy(c, "other", **CPU_BODY)["deployment"]
    assert rows("other")[0].node_id == b
    sample.REFUSE_PLACEMENT.add("other")
    r = c.patch(f"/api/deployments/{other['id']}", json={"replicas": 2})
    assert r.status_code == 409 and r.json()["detail"]["code"] == "sample_quota", r.text
    assert len(rows("other")) == 1


def test_fy_ext_006_start_and_wake_wait_with_its_reason(sample, cpus):
    """FY-EXT-006: a stopped deployment started while the extension refuses it: its replica waits, "Cannot be placed:
    <the extension's text>", with an event; an asleep one woken by a request gets 503 cannot_wake with that text at
    once."""
    c, a, b = cpus
    d = deploy(c, "chat", **CPU_BODY)["deployment"]
    assert c.post(f"/api/deployments/{d['id']}/stop").status_code == 200
    set_replica("chat", 0, state="stopped")
    sample.REFUSE_PLACEMENT.add("chat")
    assert c.post(f"/api/deployments/{d['id']}/start").status_code == 200
    why = "Cannot be placed: The sample extension's quota allows no more replicas of chat."
    [r] = rows("chat")
    assert r.node_id is None and r.reason == why
    assert why in events(c, d["id"])
    sample.REFUSE_PLACEMENT.clear()
    sleepy(c, "nap")
    sample.REFUSE_PLACEMENT.add("nap")
    r = _api(c).post("/v1/chat/completions", json={"model": "nap", "messages": [{"role": "user", "content": "hi"}]})
    assert r.status_code == 503 and err(r)["code"] == "cannot_wake", r.text
    assert "The sample extension's quota allows no more replicas of nap." in err(r)["message"]


def test_fy_ext_007_no_scale_up_it_refuses(sample, cpus, monkeypatch):
    """FY-EXT-007: automatic replicas: one more is not added while the extension refuses it (the reason is the
    extension's); once it allows, it is."""
    c, a, b = cpus
    run = Run(monkeypatch)
    auto(c)
    sample.REFUSE_PLACEMENT.add("chat")
    run.load("chat", 2)
    done = run.run(20)
    assert done == ["Wants 2 replicas, room for 1: The sample extension's quota allows no more replicas of chat."], done
    assert len(rows("chat")) == 1
    sample.REFUSE_PLACEMENT.clear()
    done = run.run(2)
    assert done and done[0].startswith("Scaled up to 2"), done
    assert len(rows("chat")) == 2


def test_fy_ext_008_machines_it_leaves_out(sample, cpus):
    """FY-EXT-008: a machine the extension's filter leaves out is never chosen (binpack would pick cpu-b) and, when
    the deployment is pinned to it, says why it cannot."""
    c, a, b = cpus
    sample.HIDDEN.add("cpu-b")
    deploy(c, "chat", **CPU_BODY)
    assert rows("chat")[0].node_id == a
    r = c.post("/api/deployments", json={"name": "pinned", "machine_id": b, **CPU_BODY})
    assert r.status_code == 409 and r.json()["detail"]["code"] == "does_not_fit", r.text
    [m] = r.json()["detail"]["machines"]
    assert m["name"] == "cpu-b" and not m["fits"] and m["reason"] == "not one of the machines this deployment may use"


# ------------------------------------------------------------------ the gateway
def test_fy_ext_009_a_refused_request_gets_its_status_and_code(sample, gw):  # noqa: F811
    """FY-EXT-009: a key the extension refuses gets its status and code in OpenAI's shape and reaches no engine,
    before the key's rate limit (the refusals take no slot of its 1 request a minute); other keys are served; the
    usage observer gets what each write added, the refusals counted as errors."""
    blocked = new_key(gw.owner, "blocked", rpm=1)["key"]
    sample.REFUSE_KEYS.add("blocked")
    api = api_client(gw.owner, blocked)
    for _ in range(2):
        r = chat(api)
        assert r.status_code == 402, r.text
        assert err(r)["code"] == "sample_quota_exhausted"
        assert err(r)["message"] == "The sample extension's token quota for blocked is used up."
    assert gw.e1.posts() == [] and gw.e2.posts() == []
    assert chat(gw.api).status_code == 200
    sample.REFUSE_KEYS.clear()
    assert chat(api).status_code == 200   # its one request this minute is still free
    assert set(err(r)) == {"message", "type", "param", "code"}   # three elements: no extra fields
    recorder.flush()
    assert sum(r["requests"] for r in sample.OBSERVED) == 4
    assert sum(r["errors"] for r in sample.OBSERVED) == 2
    assert all(r["model"] == "chat" and r["source"] == "api" and r["day"] and "prompt_tokens" in r
               for r in sample.OBSERVED)


def test_fy_ext_010_a_refused_video_job(sample, vid):  # noqa: F811
    """FY-EXT-010: POST /v1/videos is checked too: the extension's status and code, no job on any engine."""
    sample.REFUSE_KEYS.add("laptop")
    r = make(vid.api)
    assert r.status_code == 402 and err(r)["code"] == "sample_quota_exhausted", r.text
    assert all(not e.posts for e in vid.engines)
    sample.REFUSE_KEYS.clear()
    assert make(vid.api).status_code == 200


# ------------------------------------------------------------------ a broken extension
def test_fy_ext_011_a_hook_that_raises_allows(sample, gw, caplog):  # noqa: F811
    """FY-EXT-011: a placement check and a gateway check that raise are logged and allow: requests are served and
    deployments placed (an extension's bug must not stop models from serving)."""
    sample.RAISE.update({"placement_check", "gateway_check"})
    with caplog.at_level(logging.ERROR, logger="forgeyard"):
        assert chat(gw.api).status_code == 200
        r = gw.owner.post("/api/deployments", json={"name": "more", **CPU_BODY})
        assert r.status_code == 201, r.text
    text_ = "\n".join(caplog.messages)
    assert "Extension gateway check tests.fixtures.ext_sample.gateway_check failed; allowing" in text_
    assert "Extension placement check tests.fixtures.ext_sample.placement_check failed; allowing" in text_


# ------------------------------------------------------------------ what a placement check is asked (1.6.2)
@pytest.fixture()
def teams(sample, cpus, monkeypatch):
    """The two CPU machines, teams red and blue; agents are not told anything (no connection)."""
    c, a, b = cpus
    monkeypatch.setattr(hub, "poke", lambda node_id: False)
    ids = {}
    for name in ("red", "blue"):
        r = c.post("/api/teams", json={"name": name, "title": name.title()})
        assert r.status_code == 201, r.text
        ids[name] = r.json()["team"]["id"]
    return SimpleNamespace(c=c, a=a, b=b, red=ids["red"], blue=ids["blue"])


def asked(served: str) -> list[dict]:
    """What the sample's placement check was asked for that deployment, each distinct ask once, in order."""
    out: list[dict] = []
    for x in ext_sample.ASKED:
        if x["served"] == served and x not in out:
            out.append(x)
    return out


def ask(served: str, team_id, replicas: int, adding: int, release=(), replacing: bool = False) -> dict:
    return {"served": served, "team_id": team_id, "replicas": replicas, "adding": adding, "release": list(release),
            "replacing": replacing}


def test_fy_ext_012_estimate_and_deploy_ask_with_the_team_and_what_they_add(teams):
    """FY-EXT-012: the estimate and the deploy's preview are asked with the team the request names and every replica
    as added; the machine filter sees the team too; each replica placed after the deploy is asked as one added. No
    team: no team; a name no team has: 404 team_not_found (1.7.1, #465: the estimate checks the team as the deploy)."""
    c = teams.c
    r = c.post("/api/deployments/estimate", json={"name": "chat", **CPU_BODY, "team": "red", "replicas": 2})
    assert r.status_code == 200 and r.json()["placement"]["fits"] is True, r.text
    assert asked("chat") == [ask("chat", teams.red, 2, 2)]
    assert {f["team_id"] for f in ext_sample.FILTERED if f["served"] == "chat"} == {teams.red}
    ext_sample.ASKED.clear()
    assert c.post("/api/deployments/estimate", json={"name": "chat", **CPU_BODY, "team": None}).status_code == 200
    assert asked("chat") == [ask("chat", None, 1, 1)]
    r = c.post("/api/deployments/estimate", json={"name": "chat", **CPU_BODY, "team": "nobody"})
    assert r.status_code == 404 and r.json()["detail"]["code"] == "team_not_found"
    ext_sample.ASKED.clear()
    ext_sample.FILTERED.clear()
    deploy(c, "chat", **CPU_BODY, team="red", replicas=2)
    assert asked("chat") == [ask("chat", teams.red, 2, 2), ask("chat", teams.red, 2, 1)]
    assert sum(1 for x in ext_sample.ASKED if x["served"] == "chat") == 3   # the preview, then each replica
    assert all(r.node_id is not None for r in rows("chat"))
    assert {f["team_id"] for f in ext_sample.FILTERED if f["served"] == "chat"} == {teams.red}


def test_fy_ext_013_an_edit_preview_asks_for_the_new_team_and_the_replicas_it_adds(teams):
    """FY-EXT-013: an edit's preview releases the deployment's replicas and places them again: it adds only replicas
    beyond them (1 → 2: one), none when the number stays or shrinks; the team is the one the edit moves it to (another
    team, or none), else its own. A quota that refuses only added replicas refuses 1 → 2, not a change of settings."""
    c = teams.c
    d = deploy(c, "chat", **CPU_BODY, team="red")["deployment"]
    rid = rows("chat")[0].id
    path = f"/api/deployments/{d['id']}"
    for change, expected in (
            ({"team": "blue", "replicas": 2}, ask("chat", teams.blue, 2, 1, [rid], True)),
            ({"params": {"context": 2048}}, ask("chat", teams.red, 1, 0, [rid], True)),
            ({"team": None}, ask("chat", None, 1, 0, [rid], True)),
            ({"team": "red", "replicas": 2}, ask("chat", teams.red, 2, 1, [rid], True))):
        ext_sample.ASKED.clear()
        r = c.patch(path, json={**change, "dry_run": True})
        assert r.status_code == 200, r.text
        assert asked("chat") == [expected], change
    ext_sample.REFUSE_ADDING.add("chat")
    r = c.patch(path, json={"replicas": 2})
    assert r.status_code == 409 and r.json()["detail"]["code"] == "sample_quota", r.text
    assert len(rows("chat")) == 1
    assert c.patch(path, json={"params": {"context": 2048}, "team": "blue"}).status_code == 200


def test_fy_ext_014_a_rolling_restart_is_asked_as_replacing_and_keeps_serving(teams):
    """FY-EXT-014: a change that restarts the replicas of a running deployment at a quota that refuses added replicas:
    the edit is allowed; the replica that had ended for good starts again at once and the healthy one restarts after
    it (the rolling restart); each is asked as replacing (adds nothing), with the deployment's team, and is placed."""
    c = teams.c
    d = deploy(c, "chat", **CPU_BODY, team="red", replicas=2)["deployment"]
    ready("chat", 0)
    set_replica("chat", 1, state="failed", final=True)
    ext_sample.REFUSE_ADDING.add("chat")
    ext_sample.ASKED.clear()
    r = c.patch(f"/api/deployments/{d['id']}", json={"params": {"context": 2048}})
    assert r.status_code == 200 and r.json()["restart"] == "rolling", r.text
    ids = sorted(x.id for x in rows("chat"))
    assert asked("chat") == [ask("chat", teams.red, 2, 0, ids, True), ask("chat", teams.red, 2, 0, (), True)]
    one = rows("chat")[1]
    assert one.generation == 2 and one.node_id is not None and one.reason is None
    assert rows("chat")[0].generation == 1   # waits for the one before it
    ready("chat", 1)
    ext_sample.ASKED.clear()
    sweep()
    zero = rows("chat")[0]
    assert zero.generation == 2 and zero.node_id is not None and zero.reason is None
    assert asked("chat") == [ask("chat", teams.red, 2, 0, (), True)]


def test_fy_ext_015_start_and_wake_are_asked_as_new_replicas(teams):
    """FY-EXT-015: a person's Start and a request that wakes an asleep deployment start replicas: each is asked as
    one added (not replacing), with the deployment's team; a quota that refuses added replicas refuses them."""
    c = teams.c
    d = deploy(c, "chat", **CPU_BODY, team="red")["deployment"]
    assert c.post(f"/api/deployments/{d['id']}/stop").status_code == 200
    set_replica("chat", 0, state="stopped")
    ext_sample.ASKED.clear()
    assert c.post(f"/api/deployments/{d['id']}/start").status_code == 200
    assert asked("chat") == [ask("chat", teams.red, 1, 1)] and rows("chat")[0].node_id is not None
    assert c.post(f"/api/deployments/{d['id']}/stop").status_code == 200
    set_replica("chat", 0, state="stopped")
    ext_sample.REFUSE_ADDING.add("chat")
    assert c.post(f"/api/deployments/{d['id']}/start").status_code == 200
    assert rows("chat")[0].node_id is None and "quota" in rows("chat")[0].reason
    ext_sample.REFUSE_ADDING.clear()
    sleepy(c, "nap", team="blue")
    ext_sample.ASKED.clear()
    ext_sample.REFUSE_ADDING.add("nap")
    r = _api(c).post("/v1/chat/completions", json={"model": "nap", "messages": [{"role": "user", "content": "hi"}]})
    assert r.status_code == 503 and err(r)["code"] == "cannot_wake", r.text
    assert asked("nap") == [ask("nap", teams.blue, 1, 1)]


def _offline(node_id: int) -> None:
    from forgeyard.workloads import offline

    offline.server_started(utcnow() - timedelta(days=3))
    set_node(node_id, status="offline", last_heartbeat_at=utcnow() - timedelta(minutes=11))


def test_fy_ext_016_replicas_placed_again_are_asked_as_replacing(teams):
    """FY-EXT-016: a replica moved off a machine offline too long, one placed again after its download could not reach
    the source, and one whose machine was removed are each asked as replacing (adding nothing), with the deployment's
    team, so a quota that refuses added replicas lets them run elsewhere. Stopped and started again afterwards, a
    replica is a new one again."""
    from forgeyard.workloads import offline

    c, a, b = teams.c, teams.a, teams.b
    for name in ("moved", "fetched"):
        deploy(c, name, **CPU_BODY, team="red")
        assert rows(name)[0].node_id == b   # binpack
    ext_sample.REFUSE_ADDING.update({"moved", "fetched", "removed"})
    ext_sample.ASKED.clear()
    assert report(b, rows("fetched")[0], "backoff", DNS) is True
    assert rows("fetched")[0].node_id == a
    assert asked("fetched") == [ask("fetched", teams.red, 1, 0, (), True)]
    try:
        _offline(b)
        db = new_session()
        try:
            assert offline.move_off(db) == ["moved"]
            placement.place_pending(db)
        finally:
            db.close()
    finally:
        offline.server_started()
    assert rows("moved")[0].node_id == a and asked("moved") == [ask("moved", teams.red, 1, 0, (), True)]
    small = make_node("cpu-c", features=MODELS)
    cpu_row(small, vram_free=10 * GIB)
    ext_sample.REFUSE_ADDING.discard("removed")
    deploy(c, "removed", **CPU_BODY, team="blue")
    ext_sample.REFUSE_ADDING.add("removed")
    assert rows("removed")[0].node_id == small
    ext_sample.ASKED.clear()
    assert c.delete(f"/api/machines/{small}").status_code == 200
    assert rows("removed")[0].node_id == a and asked("removed") == [ask("removed", teams.blue, 1, 0, (), True)]
    dep = next(x["id"] for x in c.get("/api/deployments").json()["deployments"] if x["name"] == "moved")
    assert c.post(f"/api/deployments/{dep}/stop").status_code == 200
    set_replica("moved", 0, state="stopped")
    ext_sample.ASKED.clear()
    assert c.post(f"/api/deployments/{dep}/start").status_code == 200
    assert asked("moved") == [ask("moved", teams.red, 1, 1)] and rows("moved")[0].node_id is None


def test_fy_ext_017_a_replica_out_of_ports_is_asked_as_replacing(sample, owner, monkeypatch):
    """FY-EXT-017: a replica its agent could not give a port, taken off the machine because the count agrees, is
    asked as replacing (adding nothing) when it is placed again; a quota that refuses added replicas does not refuse
    it (it waits for a port, saying so)."""
    from tests.test_placement_ports import GUARDED, LLAMA, ranged, set_range
    from tests.test_placement_ports import report as port_report

    monkeypatch.setattr(hub, "poke", lambda node_id: False)
    seed_catalog()
    nid = make_node("tunnel", features=GUARDED, runtime_info=ranged(33000, 33003))
    r = owner.post("/api/teams", json={"name": "red", "title": "Red"})
    red = r.json()["team"]["id"]
    deploy(owner, "pair", **LLAMA, team="red", replicas=2)
    assert all(x.node_id == nid for x in rows("pair"))
    set_range(nid, 33000, 33001)
    sample.REFUSE_ADDING.add("pair")
    sample.ASKED.clear()
    second = rows("pair")[1]
    assert port_report(nid, second, "backoff", "no free host port left in 33000-33001; restarting in 2 s") is True
    sweep()
    assert asked("pair") == [ask("pair", red, 2, 0, (), True)]
    left = rows("pair")[1]
    assert left.node_id is None and "no free port" in left.reason and "quota" not in left.reason
    # Stopped while it waits, then started: it starts as a new replica (the quota refuses it now).
    dep = next(x["id"] for x in owner.get("/api/deployments").json()["deployments"] if x["name"] == "pair")
    assert owner.post(f"/api/deployments/{dep}/stop").status_code == 200
    set_replica("pair", 0, state="stopped")
    sample.ASKED.clear()
    assert owner.post(f"/api/deployments/{dep}/start").status_code == 200
    assert asked("pair") == [ask("pair", red, 2, 1)]
    assert all(x.node_id is None and "quota" in x.reason for x in rows("pair"))


def test_fy_ext_018_autoscale_asks_for_one_more_replica(sample, cpus, monkeypatch):
    """FY-EXT-018: the autoscaler's room check is asked for one added replica, with the deployment's team."""
    c, a, b = cpus
    run = Run(monkeypatch)
    d = auto(c)
    assert c.post("/api/teams", json={"name": "red", "title": "Red"}).status_code == 201
    red = c.get("/api/teams").json()["teams"][0]["id"]
    assert c.patch(f"/api/deployments/{d['id']}", json={"team": "red"}).status_code == 200
    sample.REFUSE_ADDING.add("chat")
    sample.ASKED.clear()
    run.load("chat", 2)
    assert run.run(20) == ["Wants 2 replicas, room for 1: The sample extension's quota allows no more replicas of "
                           "chat."]
    assert asked("chat") == [ask("chat", red, 1, 1)]


def test_fy_ext_019_a_gateway_refusal_carries_its_extra_fields(sample, gw, vid):  # noqa: F811
    """FY-EXT-019: a gateway check that answers a 4th element (a dict) puts its fields into the error body next to the
    four of every error, for chat and for video jobs; it cannot replace those four (code, message, type, param)."""
    sample.EXTRA_FIELDS.update({"resets_at": "2026-12-01T00:00:00Z", "limit_tokens": 1000, "code": "other",
                                "message": "other", "type": "other", "param": "other"})
    blocked = new_key(gw.owner, "blocked")["key"]
    sample.REFUSE_KEYS.update({"blocked", "laptop"})
    r = chat(api_client(gw.owner, blocked))
    assert r.status_code == 402, r.text
    assert err(r) == {"message": "The sample extension's token quota for blocked is used up.",
                      "type": "insufficient_quota", "param": None, "code": "sample_quota_exhausted",
                      "resets_at": "2026-12-01T00:00:00Z", "limit_tokens": 1000}
    r = make(vid.api)
    assert r.status_code == 402 and err(r)["code"] == "sample_quota_exhausted", r.text
    assert err(r)["resets_at"] == "2026-12-01T00:00:00Z" and err(r)["limit_tokens"] == 1000


def test_fy_ext_020_a_move_to_another_team_that_an_extension_refuses_is_not_applied(teams):
    """FY-EXT-020: an edit that only moves a running deployment to another team restarts nothing, but it is placement
    for the new team: when the extension refuses the plan the edit answers 409 with the extension's code and the team
    stays; a move it does not refuse is applied."""
    c = teams.c
    d = deploy(c, "chat", **CPU_BODY, team="red")["deployment"]
    path = f"/api/deployments/{d['id']}"
    ext_sample.REFUSE_PLACEMENT.add("chat")
    r = c.patch(path, json={"team": "blue"})
    assert r.status_code == 409 and r.json()["detail"]["code"] == "sample_quota", r.text
    assert c.get(path).json()["deployment"]["team"]["name"] == "red"
    ext_sample.REFUSE_PLACEMENT.discard("chat")
    r = c.patch(path, json={"team": "blue"})
    assert r.status_code == 200, r.text
    assert c.get(path).json()["deployment"]["team"]["name"] == "blue"


# ------------------------------------------------------------------ reading the logs (1.6.3, #40)
def _notes() -> list[str]:
    with get_engine().connect() as conn:
        return [r[0] for r in conn.execute(text("SELECT text FROM ext_sample_notes ORDER BY id"))]


def _audit(*rows) -> None:
    """Audit events with the ids and ages (seconds) given, as (id, age)."""
    db = new_session()
    try:
        for row_id, age in rows:
            db.add(AuditEvent(id=row_id, at=utcnow() - timedelta(seconds=age), action="sample.test", detail={}))
        db.commit()
    finally:
        db.close()


def _read_audit(after_id=0, **kw):
    db = new_session()
    try:
        return audit.rows_after(db, after_id, **kw)
    finally:
        db.close()


def test_fy_ext_021_a_background_job_runs_again_and_again_in_its_own_session(sample, caplog):
    """FY-EXT-021: an extension's job runs every few seconds while the server runs, in a session of its own that is
    committed (what it wrote is there); a run that raises is logged and the job runs again."""
    sample.RAISE.add("background")
    sample.EXPORTING.add("on")
    with caplog.at_level(logging.ERROR, logger="forgeyard"):
        with make_client():
            wait_until(lambda: len(_notes()) >= 2, "two runs that stored a note")
        assert any("background job" in m and "export_job" in m for m in caplog.messages)
    assert _notes()[:2] == ["run 2", "run 3"]   # run 1 raised and stored nothing


def test_fy_ext_022_the_job_reads_both_logs_as_export_events(sample, gw):  # noqa: F811
    """FY-EXT-022: through the read helpers the job gets every request-log row once, in order, as an export event:
    schema 1, stream, an id "<install id>:<stream>:<row id>" that stays the same, and the row as stored (export_row:
    every column, the request log's own `stream` column too; the time as UTC with a Z); and the audit log's events the
    same way."""
    for _ in range(3):
        assert chat(gw.api).status_code == 200
    requestlog.write()
    sample.EXPORTING.add("on")
    def requests():
        got = [e for e in sample.EXPORTED if e["stream"] == "requests"]
        return got if len(got) >= 3 else None

    got = wait_until(requests, "three request events")
    db = new_session()
    try:
        stored_rows = list(db.scalars(select(RequestLog).order_by(RequestLog.id)).all())
        install = db.get(ServerSetting, exports.INSTALL_KEY).value["value"]
    finally:
        db.close()
    assert len(install) == 32 and len(stored_rows) == 3
    assert [e["row"]["row_id"] for e in got] == [r.id for r in stored_rows]   # each once, in order
    for e, r in zip(got, stored_rows):
        assert set(e) == {"schema", "stream", "id", "row"} and e["schema"] == 1
        assert e["id"] == f"{install}:requests:{r.id}"
        row = e["row"]
        assert set(row) == {"row_id", *requestlog.COLUMNS}
        assert row["request_id"] == r.request_id and row["status"] == 200 and row["model"] == "chat"
        assert row["stream"] is False and row["at"] == as_utc(r.at).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
    db = new_session()
    try:   # the cursor moves on: each row once, then nothing
        first = requestlog.rows_after(db, 0, 2)
        second = requestlog.rows_after(db, first.cursor, 2)
        assert [e["row"]["row_id"] for e in first.rows + second.rows] == [r.id for r in stored_rows]
        assert requestlog.rows_after(db, second.cursor).rows == [] and second.cursor == stored_rows[-1].id
    finally:
        db.close()
    audit_events = wait_until(lambda: [e for e in sample.EXPORTED if e["stream"] == "audit"], "audit events")
    first = audit_events[0]
    assert first["id"] == f"{install}:audit:{first['row']['row_id']}"
    assert set(first["row"]) == {"row_id", "at", "action", "actor_id", "actor_name", "target", "ip", "detail"}
    assert len({e["id"] for e in audit_events}) == len(audit_events)   # each once


def test_fy_ext_023_a_retention_floor_keeps_rows_until_the_hard_cap(sample, client, caplog):
    """FY-EXT-023: past the retention, rows from the extension's floor up survive a prune and the ones below it go;
    rows more than the hard cap past the retention go even above the floor, and the log says how many; a floor that
    raises keeps every row (but the hard cap still applies); no floor (None) prunes by age only."""
    from tests.test_request_log import _old_rows

    now = utcnow()
    days = requestlog.current.value.retention_days
    past_cap = now - timedelta(days=days + requestlog.HARD_CAP_DAYS + 1)
    _old_rows(3, past_cap)                                    # ids 1-3: past the hard cap
    _old_rows(4, now - timedelta(days=days + 1))              # ids 4-7: past the retention
    _old_rows(2, now - timedelta(days=1))                     # ids 8-9: inside it

    def ids() -> list[int]:
        db = new_session()
        try:
            return list(db.scalars(select(RequestLog.id).order_by(RequestLog.id)).all())
        finally:
            db.close()

    sample.FLOOR["requests"] = 2
    with caplog.at_level(logging.WARNING, logger="forgeyard"):
        assert requestlog.prune(now, pause=0) == 3        # 1 below the floor; 2 and 3 past the hard cap
    assert ids() == [4, 5, 6, 7, 8, 9]
    assert any("2 rows from id 2" in m for m in caplog.messages)
    sample.FLOOR["requests"] = 6
    extensions.registry.retention_floor(lambda db, stream: 8)   # a second floor: the lowest one counts
    assert requestlog.prune(now, pause=0) == 2 and ids() == [6, 7, 8, 9]
    extensions.registry.retention_floors.pop()
    sample.RAISE.add("retention_floor")
    _old_rows(1, past_cap)                                    # id 10
    assert requestlog.prune(now, pause=0) == 1 and ids() == [6, 7, 8, 9]
    sample.RAISE.clear()
    sample.FLOOR.clear()                                      # the hook answers None: by age only
    assert requestlog.prune(now, pause=0) == 2 and ids() == [8, 9]


def test_fy_ext_024_audit_rows_that_commit_late_are_read_after_all(no_extension, client, monkeypatch):
    """FY-EXT-024: audit.rows_after answers events in id order up to the horizon; an id it skipped comes back in
    `missing`, and once that event commits it is answered by the next call that rechecks it; an id whose next event is
    older than the recheck window is given up (also one waited for since an earlier call); at most `limit` events;
    at most MAX_MISSING ids waited for (the newest); a recheck id above the cursor is not answered twice."""
    _audit((1, 120), (2, 110), (4, 100), (5, 5))       # 3 not committed yet, 5 younger than the horizon
    page = _read_audit(0, horizon_s=30)
    assert [e["row"]["row_id"] for e in page.rows] == [1, 2, 4] and page.cursor == 4 and page.missing == (3,)
    assert _read_audit(page.cursor, horizon_s=30, recheck=page.missing).rows == []   # 3 still missing, 5 too young
    _audit((3, 115))                                   # 3 commits after 4
    later = _read_audit(page.cursor, horizon_s=0, recheck=page.missing)
    assert [e["row"]["row_id"] for e in later.rows] == [3, 5] and later.cursor == 5 and later.missing == ()
    # A gap whose next event is older than the recheck window: a rolled-back transaction, given up.
    _audit((6, audit.RECHECK_SECONDS + 60), (8, audit.RECHECK_SECONDS + 50))
    page = _read_audit(5, horizon_s=0, recheck=(6,))   # an id above the cursor is answered once, as a new row
    assert [e["row"]["row_id"] for e in page.rows] == [6, 8] and page.missing == ()
    assert [e["row"]["row_id"] for e in _read_audit(0, horizon_s=0, limit=2).rows] == [1, 2]
    page = _read_audit(8, horizon_s=0, recheck=(3, 7))
    assert [e["row"]["row_id"] for e in page.rows] == [3] and page.cursor == 8 and page.missing == ()
    monkeypatch.setattr(audit, "MAX_MISSING", 2)
    _audit((13, 10))                                   # 9-12 skipped, its next event is recent
    assert _read_audit(8, horizon_s=0).missing == (11, 12)
    assert _read_audit(13, horizon_s=0, recheck=(1, 2, 7)).missing == ()   # 7: its next event is old, given up
    _audit((15, 9), (17, 8), (19, 7))                 # three gaps of one id: still the newest two
    assert _read_audit(13, horizon_s=0).missing == (16, 18)


@pytest.mark.postgres  # SQLite writes one transaction at a time
def test_fy_ext_025_on_postgresql_a_lower_id_committed_after_a_higher_one_is_read(no_extension, client):
    """FY-EXT-025: two real transactions: the first takes an id and commits after the second; a reader that already
    moved past the second's id gets the first's event on its next call (with `recheck`), never losing it."""
    first, second = new_session(), new_session()
    try:
        audit.record(first, "sample.first", actor_name="a")
        first.flush()                                  # takes the lower id, not committed
        audit.record(second, "sample.second", actor_name="b")
        second.commit()
        page = _read_audit(0, horizon_s=0)
        assert [e["row"]["action"] for e in page.rows] == ["sample.second"] and len(page.missing) == 1
        first.commit()
    finally:
        first.close()
        second.close()
    later = _read_audit(page.cursor, horizon_s=0, recheck=page.missing)
    assert [e["row"]["action"] for e in later.rows] == ["sample.first"] and later.missing == ()
    assert later.rows[0]["row"]["row_id"] < page.rows[0]["row"]["row_id"]



# ------------------------------------------------------------------ GPU filter (1.7.1, #465)
from tests.test_scheduler import deploy as sch_deploy, fleet, reps  # noqa: E402,F401  (the fixture)

ESTIMATES = [{"name": "chat", "model": "qwen3-4b", "recipe": "vllm", "params": {"share": "vram"}},
             {"name": "embed", "model": "qwen3-embedding-0.6b", "recipe": "vllm-pooling"},
             {"name": "asr", "model": "faster-whisper-small", "recipe": "faster-whisper"},
             {"name": "big", "model": "qwen3-4b", "recipe": "vllm", "params": {"gpus": 2}}]


def _estimates(c) -> list[bytes]:
    out = []
    for body in ESTIMATES:
        r = c.post("/api/deployments/estimate", json=body)
        assert r.status_code == 200, r.text
        out.append(r.content)
    return out


def test_fy_ext_035_a_gpu_filter_that_keeps_every_card_changes_no_placement(fleet, monkeypatch):  # noqa: F811
    """FY-EXT-035 (rule 1): with no GPU filter, with one that keeps every card, and with one that raises (logged,
    every card stays), the estimates of four deployments are byte for byte the same, and a deployment lands on the
    same card (speech on the 4090's #1, binpack)."""
    c, _, _ = fleet
    before = _estimates(c)
    calls = []

    def keep_all(db, ctx, node, cards):
        calls.append(node.name)
        return cards

    monkeypatch.setattr(extensions.registry, "gpu_filters", [keep_all])
    assert _estimates(c) == before and calls
    monkeypatch.setattr(extensions.registry, "gpu_filters", [lambda db, ctx, node, cards: 1 / 0])
    assert _estimates(c) == before
    monkeypatch.setattr(extensions.registry, "gpu_filters", [keep_all])
    r = reps(c, sch_deploy(c, "asr", "faster-whisper-small", "faster-whisper"))[0]
    assert (r["machine"]["name"], [g["index"] for g in r["gpus"]]) == ("rtx", [1])


def test_fy_ext_036_a_gpu_filter_keeps_a_deployment_to_its_cards(fleet, monkeypatch):  # noqa: F811
    """FY-EXT-036: a GPU filter that leaves the 4090's #0 only puts speech there (binpack alone picks #1), and the
    A100, left with none of its cards, says "none of the GPUs it may use here"; the filter is asked with the
    deployment's context and each machine."""
    c, _, _ = fleet
    seen = set()

    def only_rtx0(db, ctx, node, cards):
        seen.add((ctx.recipe.name, node.name))
        return [a for a in cards if node.name == "rtx" and a.index == 0]

    monkeypatch.setattr(extensions.registry, "gpu_filters", [only_rtx0])
    est = c.post("/api/deployments/estimate", json=ESTIMATES[2]).json()
    verdicts = {m["name"]: m for m in est["placement"]["machines"]}
    assert verdicts["a100"]["fits"] is False and verdicts["a100"]["reason"] == "none of the GPUs it may use here"
    assert {("faster-whisper", "a100"), ("faster-whisper", "rtx")} <= seen
    r = reps(c, sch_deploy(c, "asr", "faster-whisper-small", "faster-whisper"))[0]
    assert (r["machine"]["name"], [g["index"] for g in r["gpus"]]) == ("rtx", [0])


def test_fy_ext_037_a_gpu_filter_may_say_why_a_machine_has_no_card(fleet, monkeypatch):  # noqa: F811
    """FY-EXT-037: a GPU filter that answers (cards, reason) and leaves the A100 none of its cards: the A100's verdict
    gives that reason; on the 4090, where cards are left, the reason is not used and speech is placed there."""
    c, _, _ = fleet

    def reserved(db, ctx, node, cards):
        return ([], "reserved elsewhere") if node.name == "a100" else (cards, "never shown")

    monkeypatch.setattr(extensions.registry, "gpu_filters", [reserved])
    est = c.post("/api/deployments/estimate", json=ESTIMATES[2]).json()
    verdicts = {m["name"]: m for m in est["placement"]["machines"]}
    assert verdicts["a100"]["fits"] is False and verdicts["a100"]["reason"] == "reserved elsewhere"
    assert verdicts["rtx"]["fits"] is True and verdicts["rtx"].get("reason") in (None, "")
    r = reps(c, sch_deploy(c, "asr", "faster-whisper-small", "faster-whisper"))[0]
    assert r["machine"]["name"] == "rtx"
