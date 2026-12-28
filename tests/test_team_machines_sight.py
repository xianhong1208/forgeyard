"""Machines belong to teams (1.7.1, #465): the safety test. No /api answer to someone who is not an admin names a
machine they do not see, and none gives any machine's address or host name (FY-TEAM-014, FY-TEAM-015).

The fixture has three machines with marker names, host names and addresses: `zz-mark-a` (team a), `zz-mark-b` (team
b) and `zz-mark-x` (no team: the shared pool); deployments on each, events and a placement reason that name all three,
downloads, engine trials, request log rows and GPU hours on each. Three people walk every /api route:

- `pu`: a plain user, member of team a: sees no machine;
- `opa`: operator of team a: sees zz-mark-a and the shared pool, not zz-mark-b;
- `pool`: an operator of the shared pool (users.pool_operator, as every operator from before 1.7.1): sees zz-mark-x.

Every route the app has is classified below: GET routes are all called (with every id of the fixture, the hidden
machines' too); other routes are admin-only (called, and must answer 403), called by FY-TEAM-015 with real bodies, or
exempt with the reason. A new route fails FY-TEAM-014 until it is classified.
"""

from __future__ import annotations

import json
import re
from types import SimpleNamespace

import pytest
from sqlalchemy import select

from forgeyard.db import (EngineTrial, GpuUsageDaily, ModelDownload, Node, RequestLog, User, Workload, WorkloadEvent,
                          new_session, utcnow)
from tests.conftest import add_user, server_stopped, sign_in
from tests.gateway_helpers import make_ready
from tests.test_scheduler import MODELS, deploy, seed_catalog
from tests.workload_helpers import make_node

PW = "quiet-meadow-4821"
MARK = {k: {"name": f"zz-mark-{k}", "hostname": f"hz-{k}.mark.example", "ip": f"203.0.113.1{i}"}
        for i, k in enumerate("abx")}
SEES = {"pu": set(), "opa": {"a", "x"}, "pool": {"x"}}


def _app_routes(app) -> dict[tuple[str, str], object]:
    """(method, path) → the route's dependency tree, for every /api route of the app."""
    out = {}
    for r in app.routes:
        for c in (r.effective_route_contexts() if hasattr(r, "effective_route_contexts") else [r]):
            path = getattr(c, "path", "") or ""
            if path.startswith("/api"):
                out.update({(m, path): getattr(c, "dependant", None)
                            for m in sorted(getattr(c, "methods", None) or []) if m != "HEAD"})
    return out


def _needs_admin(dependant) -> bool:
    """The route depends on require_admin (its body may then be read first: 422 before 403)."""
    from forgeyard.api.deps import require_admin

    return dependant is not None and any(d.call is require_admin or _needs_admin(d) for d in dependant.dependencies)


# ------------------------------------------------------------------ the classification of every non-GET route
ADMIN = "admin"        # called by each person: must answer 403
CHECKED = "checked"    # called by FY-TEAM-015 with real bodies
ROUTES = {
    # Signing in and one's own account: answers name no machine.
    **{("POST", p): "own account, no machine data" for p in (
        "/api/auth/setup", "/api/auth/login", "/api/auth/mfa", "/api/auth/logout", "/api/auth/register",
        "/api/auth/password", "/api/auth/sessions/end-others", "/api/auth/password-link/check",
        "/api/auth/password-link", "/api/auth/mfa/totp/start", "/api/auth/mfa/totp",
        "/api/auth/mfa/factors/{factor_id}/remove", "/api/auth/mfa/recovery-codes", "/api/auth/sso/start",
        "/api/auth/sso/finish", "/api/auth/sso/unlink", "/api/onboarding/seen")},
    ("DELETE", "/api/auth/sessions/{public_id}"): "own account, no machine data",
    ("PUT", "/api/onboarding"): "own preferences, no machine data",
    # Keys, teams, batches, videos, the Playground: answers about keys, people and model output, no machine.
    ("POST", "/api/keys"): "API keys, no machine data", ("PATCH", "/api/keys/{key_id}"): "API keys, no machine data",
    ("DELETE", "/api/keys/{key_id}"): "API keys, no machine data",
    ("PUT", "/api/teams/{name}/members/{username}"): "team members, no machine data",
    ("DELETE", "/api/teams/{name}/members/{username}"): "team members, no machine data",
    ("POST", "/api/batches/{public_id}/cancel"): "own batches, no machine data",
    ("POST", "/api/playground/videos"): "the gateway's answer (names deployment#replica, never a machine)",
    ("DELETE", "/api/playground/videos/{video_id}"): "own videos, no machine data",
    ("POST", "/api/playground/vision/{workload}/{task}"): "the gateway's answer (names no machine)",
    ("POST", "/api/playground/{endpoint:path}"): "the gateway's answer (names no machine)",
    ("POST", "/api/providers/where"): "cloud providers' regions, no machine data",
    # 1.8.1 (#41) training datasets and jobs: no machine is named until jobs are placed (a later phase).
    ("POST", "/api/training/datasets"): "training datasets, no machine data",
    ("DELETE", "/api/training/datasets/{public_id}"): "training datasets, no machine data",
    ("POST", "/api/training/jobs"): "training jobs, not placed yet: no machine data",
    ("POST", "/api/training/jobs/{public_id}/cancel"): "training jobs, not placed yet: no machine data",
    # 1.8.1 (#623): the answer names only the machine the job ran on (`checkpoint.machine`, as its started event), one
    # of the job's team's machines when it was placed (training/dispatch.py _candidates); who may: FY-TRN-100
    ("POST", "/api/training/jobs/{public_id}/retry"): "training jobs: only the job's own machine, as its events",
    ("POST", "/api/training/jobs/{public_id}/restart"): "training jobs: only the job's own machine, as its events",
    # Removed in 1.5.3: 410 with a deployment's name.
    **{(m, p): "410 Gone (forgeyard/removed.py), names a deployment only" for m, p in (
        ("POST", "/api/workloads"), ("PUT", "/api/workloads/{workload_id}/gateway"),
        ("POST", "/api/workloads/{workload_id}/stop"), ("POST", "/api/workloads/{workload_id}/start"),
        ("DELETE", "/api/workloads/{workload_id}"))},
    **{(m, "/api/{rest:path}"): "404 No such API route" for m in ("DELETE", "PATCH", "POST", "PUT")},
    # Admins only.
    **{k: ADMIN for k in (
        ("POST", "/api/identity-provider/check"), ("PUT", "/api/identity-provider"), ("POST", "/api/identity-provider"),
        ("PUT", "/api/identity-provider/{provider_id}"), ("DELETE", "/api/identity-provider"),
        ("DELETE", "/api/identity-provider/{provider_id}"), ("PUT", "/api/users/mfa-policy"), ("POST", "/api/users"),
        ("PATCH", "/api/users/{user_id}"), ("DELETE", "/api/users/{user_id}"),
        ("POST", "/api/users/{user_id}/password-link"), ("POST", "/api/users/{user_id}/sign-out"),
        ("POST", "/api/users/{user_id}/mfa-reset"), ("POST", "/api/teams"), ("PATCH", "/api/teams/{name}"),
        ("DELETE", "/api/teams/{name}"), ("PUT", "/api/requests/settings"), ("PUT", "/api/batches/settings"),
        ("PUT", "/api/training/settings"),
        ("POST", "/api/notify/channels"), ("PATCH", "/api/notify/channels/{channel_id}"),
        ("DELETE", "/api/notify/channels/{channel_id}"), ("POST", "/api/notify/channels/{channel_id}/test"),
        ("PATCH", "/api/notify/kinds/{kind}"), ("POST", "/api/notify/alerts/{alert_id}/mute"),
        ("PUT", "/api/notify/heartbeat"), ("DELETE", "/api/notify/heartbeat"), ("POST", "/api/backups/passphrase"),
        ("PUT", "/api/backups/schedule"), ("POST", "/api/backups/run"), ("POST", "/api/backups/restored/release"),
        ("POST", "/api/backups/restored/reviewed"), ("POST", "/api/machines/join-tokens"),
        ("DELETE", "/api/machines/join-tokens/{public_id}"), ("POST", "/api/machines/{machine_id}/revoke"),
        ("DELETE", "/api/machines/{machine_id}"), ("PUT", "/api/machines/{machine_id}/gpu-allowlist"),
        ("PUT", "/api/machines/{machine_id}/fetch-via"), ("PUT", "/api/machines/{machine_id}/reach-via"),
        ("PUT", "/api/machines/{machine_id}/teams"), ("POST", "/api/machines/{machine_id}/images"),
        ("POST", "/api/machines/{machine_id}/images/copy"), ("POST", "/api/machines/{machine_id}/engine-images/remove"),
        ("POST", "/api/models/inspect"), ("POST", "/api/models"), ("PATCH", "/api/models/{model_id}"),
        ("DELETE", "/api/models/{model_id}"), ("POST", "/api/recipes"), ("PUT", "/api/recipes/{name}"),
        ("DELETE", "/api/recipes/{name}"), ("PUT", "/api/hf-token"), ("DELETE", "/api/hf-token"),
        ("PUT", "/api/model-sources"), ("POST", "/api/engine-updates/check"), ("POST", "/api/recipes/{name}/try"),
        ("PUT", "/api/keys/limits"), ("PUT", "/api/keys/cloud"), ("PUT", "/api/budgets/people/{user_id}"),
        ("PUT", "/api/budgets/providers/{provider_id}"), ("POST", "/api/providers"),
        ("PATCH", "/api/providers/{provider_id}"), ("POST", "/api/providers/{provider_id}/clone"),
        ("DELETE", "/api/providers/{provider_id}"), ("POST", "/api/providers/{provider_id}/test"),
        ("POST", "/api/providers/{provider_id}/models"), ("PATCH", "/api/provider-models/{model_id}"),
        ("DELETE", "/api/provider-models/{model_id}"), ("POST", "/api/prices/openrouter/preview"),
        ("POST", "/api/prices/openrouter/apply"), ("POST", "/api/routes"), ("PUT", "/api/routes/{route_id}"),
        ("DELETE", "/api/routes/{route_id}"), ("POST", "/api/advisor/snooze"), ("POST", "/api/advisor/secret-key-backup"),
        ("POST", "/api/secret-key/backup"))},
    # Operators' actions: FY-TEAM-015 calls each with real bodies, on the machines and deployments of the fixture.
    **{k: CHECKED for k in (
        ("POST", "/api/deployments/estimate"), ("POST", "/api/deployments"), ("POST", "/api/deployments/{dep_id}/stop"),
        ("POST", "/api/deployments/{dep_id}/start"), ("PATCH", "/api/deployments/{dep_id}"),
        ("DELETE", "/api/deployments/{dep_id}"), ("POST", "/api/deployments/{dep_id}/try"), ("POST", "/api/downloads"),
        ("POST", "/api/downloads/{download_id}/cancel"), ("POST", "/api/machines/{machine_id}/cache/remove"),
        ("POST", "/api/machines/{machine_id}/cache/remove-partial"), ("POST", "/api/recipes/{name}/trials"),
        ("POST", "/api/engine-trials/{trial_id}/cancel"))},
}


# ------------------------------------------------------------------ the fixture
def _db(fn):
    db = new_session()
    try:
        out = fn(db)
        db.commit()
        return out
    finally:
        db.close()


@pytest.fixture()
def marked(owner):
    seed_catalog()
    nodes = {k: make_node(m["name"], features=MODELS + ("replica_keys",)) for k, m in MARK.items()}

    def addresses(db):
        for k, nid in nodes.items():
            n = db.get(Node, nid)
            n.hostname, n.ip = MARK[k]["hostname"], MARK[k]["ip"]
            n.model_cache = {"ok": True, "free_bytes": 10**12, "cached": []}
    _db(addresses)
    for t in ("a", "b"):
        assert owner.post("/api/teams", json={"name": f"team-{t}"}).status_code == 201
    for k in ("a", "b"):
        r = owner.put(f"/api/machines/{nodes[k]}/teams", json={"teams": [f"team-{k}"]})
        assert r.status_code == 200, r.text
    for name in ("pu", "opa", "pool"):
        add_user(owner, name)
    assert owner.put("/api/teams/team-a/members/pu", json={"role": "member"}).status_code == 200
    assert owner.put("/api/teams/team-a/members/opa", json={"role": "operator"}).status_code == 200
    r = owner.patch(f"/api/users/{_db(lambda db: db.scalar(select(User.id).where(User.username == 'pool')))}",
                    json={"pool_operator": True})
    assert r.status_code == 200, r.text
    deps = {}
    for k, team in (("a", "team-a"), ("b", "team-b"), ("x", None)):
        body = deploy(owner, f"dep-{k}", "qwen3-1.7b-gguf", "llama-cpp", params={"gpus": 0, "threads": 2}, wait=True,
                      served_name=f"chat-{k}", machine_id=nodes[k], **({"team": team} if team else {}))
        deps[k] = body["deployment"]["id"]
        make_ready(f"dep-{k}", [(nodes[k], 9000, "s")])
    # A team-a deployment pinned to team b's machine (an admin's choice), waiting, its reason naming every machine.
    deps["p"] = deploy(owner, "dep-p", "qwen3-1.7b-gguf", "llama-cpp", params={"gpus": 0, "threads": 2}, wait=True,
                       served_name="chat-p", machine_id=nodes["b"], team="team-a")["deployment"]["id"]
    every = "; ".join(f"{m['name']} ({m['hostname']}, {m['ip']}): full" for m in MARK.values())

    def history(db):
        for w in db.scalars(select(Workload)).all():
            db.add(WorkloadEvent(workload_id=w.id, kind="placed", message=f"placed on {every}"))
            for r in w.replicas:
                k = {v: k for k, v in nodes.items()}.get(r.node_id)
                if k is not None:   # the replica's address is its machine's
                    r.ports = [{"name": "http", "port": 8080, "host_port": 9000, "address": MARK[k]["ip"]}]
                if w.name == "dep-p":
                    r.node_id, r.state, r.reason = None, "pending", f"Cannot be placed: {every}"
        for i, (k, nid) in enumerate(nodes.items()):
            db.add(ModelDownload(model_id=None, node_id=nid, recipe="llama-cpp", state="failed", requested_by="owner",
                                 reason=f"{MARK[k]['name']} could not reach {MARK[k]['hostname']}"))
            db.add(EngineTrial(recipe="llama-cpp", engine="llama.cpp", engine_version="1", model_name="qwen3-1.7b-gguf",
                               task="chat", node_id=nid, machine_name=MARK[k]["name"], requested_by="owner",
                               deadline_at=utcnow(), state="failed", summary=f"on {MARK[k]['name']}"))
            for who in ("pu", "opa", "pool"):
                uid = db.scalar(select(User.id).where(User.username == who))
                db.add(RequestLog(at=utcnow(), request_id=f"01HZZZZZZZZZZZZZZZZZZZZ{who[:2].upper()}{i}", source="api",
                                  user_id=uid, endpoint="chat/completions", model=f"chat-{k}", deployment_id=deps[k],
                                  node_id=nid, replica_id=1, status=200))
            db.add(GpuUsageDaily(day=utcnow().strftime("%Y-%m-%d"), deployment_id=deps[k], team_id=1, node_id=nid,
                                 vendor="cpu", gpu_model="cpu", gpu_ms=1000))
    _db(history)
    people = {n: sign_in(owner, n, PW) for n in SEES}
    return SimpleNamespace(owner=owner, nodes=nodes, deps=deps, people=people)


# ------------------------------------------------------------------ what an answer must not hold
def _forbidden(who: str) -> list[str]:
    out = []
    for k, m in MARK.items():
        out += [m["hostname"], m["ip"]]          # nobody but admins sees addresses
        if k not in SEES[who]:
            out.append(m["name"])
    return out


def _ids_named(body, keys=("machine_id", "node_id", "source_id")) -> set:
    found = set()

    def walk(x, parent=None):
        if isinstance(x, dict):
            for k, v in x.items():
                if k in keys and isinstance(v, int):
                    found.add(v)
                if k == "id" and parent == "machine" and isinstance(v, int):
                    found.add(v)
                walk(v, k)
        elif isinstance(x, list):
            for v in x:
                walk(v, parent)
    walk(body)
    return found


def assert_clean(who: str, marked, label: str, r) -> None:
    text = r.text
    leaked = [w for w in _forbidden(who) if re.search(rf"(?<![\w.-]){re.escape(w)}(?![\w-])", text)]
    if leaked:
        at = text.find(leaked[0])
        raise AssertionError(f"{who}: {label} ({r.status_code}) names {leaked}: …{text[max(0, at - 300):at + 100]}…")
    try:
        body = r.json()
    except (json.JSONDecodeError, ValueError):
        return
    hidden = {marked.nodes[k] for k in MARK if k not in SEES[who]}
    named = _ids_named(body) & hidden
    assert not named, f"{who}: {label} names hidden machine ids {named}: {text[:600]}"


def _values(marked) -> dict:
    db = new_session()
    try:
        trials = list(db.scalars(select(EngineTrial.id)).all())
        reqs = list(db.scalars(select(RequestLog.request_id)).all())
        workloads = list(db.scalars(select(Workload.id)).all())
        downloads = list(db.scalars(select(ModelDownload.id)).all())
    finally:
        db.close()
    return {"machine_id": list(marked.nodes.values()), "dep_id": list(marked.deps.values()), "workload_id": workloads,
            "ordinal": [0], "trial_id": trials, "request_id": reqs, "ref": ["qwen3-1.7b-gguf"],
            "public_id": ["nope"], "route_id": [1], "provider_id": [1], "video_id": ["nope"], "lang": ["en"],
            "slug": ["nope"], "rest": ["nope"], "download_id": downloads, "user_id": [1], "factor_id": [1],
            "channel_id": [1], "kind": ["nope"], "alert_id": [1], "model_id": [1], "key_id": ["nope"],
            "username": ["nope"], "workload": ["nope"], "task": ["nope"], "endpoint": ["nope"],
            ("/api/teams/{name}", "name"): ["team-a", "team-b"], ("/api/recipes/{name}", "name"): ["llama-cpp"],
            ("/api/recipes/{name}/trials", "name"): ["llama-cpp"], ("/api/recipes/{name}/try", "name"): ["llama-cpp"], ("/api/backups/files/{name}", "name"): ["nope"]}


# Admin routes whose body is read before the caller is checked (an async route's own check).
ADMIN_BODIES = {"/api/machines/{machine_id}/images/copy": {"source_id": 1, "image": "x"},
                "/api/machines/{machine_id}/engine-images/remove": {"image": "x"},
                "/api/recipes/{name}/try": {"version": "1"}}


# Query strings worth adding to a GET route (filters by machine, grouping by machine).
QUERIES = {
    "/api/downloads": ["", "?machine_id={a}", "?machine_id={b}", "?machine_id={x}", "?engine=llama-cpp"],
    "/api/downloads/targets": ["?recipe=llama-cpp", "?model_id=1"],
    "/api/requests": ["", "?machine={a}", "?machine={b}", "?everyone=true"],
    "/api/requests/download": ["", "?machine={b}"],
    "/api/usage/gpu": ["", "?group=machine", "?group=machine&team=team-a"],
}


def _expand(path: str, values: dict) -> list[str]:
    params = re.findall(r"{(\w+)(?::\w+)?}", path)
    urls = [path]
    for p in params:
        vals = values.get((path, p), values.get(p))
        assert vals is not None, f"FY-TEAM-014: give values for {{{p}}} of {path}"
        urls = [re.sub(r"{" + p + r"(?::\w+)?}", str(v), u) for u in urls for v in vals]
    return urls


def test_fy_team_014_no_answer_names_a_machine_the_caller_does_not_see(marked):
    """FY-TEAM-014: every /api route is classified; every GET route (with every id of the fixture, hidden machines'
    too, and machine filters) answers each of pu, opa and pool without the names of machines they do not see, without
    any machine's host name or address, and without the ids of hidden machines in machine fields; admin-only routes
    answer them 403."""
    found = _app_routes(marked.owner.app)
    routes = list(found)
    unclassified = sorted(f"{m} {p}" for m, p in routes if m != "GET" and (m, p) not in ROUTES)
    assert not unclassified, f"classify these routes in tests/test_team_machines_sight.py: {unclassified}"
    gone = sorted(f"{m} {p}" for m, p in ROUTES if (m, p) not in set(routes))
    assert not gone, f"routes classified that the app no longer has: {gone}"
    values = _values(marked)
    ids = {k: v for k, v in marked.nodes.items()}
    calls = 0
    for who, c in marked.people.items():
        for method, path in routes:
            if method == "GET":
                for url in _expand(path, values):
                    for q in QUERIES.get(path, [""]):
                        r = c.get(url + q.format(**ids))
                        assert r.status_code < 500, (who, url + q, r.status_code, r.text[:300])
                        assert_clean(who, marked, f"GET {url + q}", r)
                        calls += 1
            elif ROUTES[(method, path)] == ADMIN:
                if _needs_admin(found[(method, path)]):
                    continue
                url = _expand(path, values)[0]
                r = c.request(method, url, json=ADMIN_BODIES.get(path, {}))
                assert r.status_code == 403, (who, method, url, r.status_code, r.text[:300])
                assert_clean(who, marked, f"{method} {url}", r)
                calls += 1
    assert calls > 300


def test_fy_team_015_operators_actions_name_only_machines_they_see(marked, monkeypatch):
    """FY-TEAM-015: the operators' actions (deploy, estimate, change, stop, start, delete, Try it, downloads, the model
    cache, engine trials) on every machine and deployment of the fixture: refused for machines and deployments the
    caller does not see or manage (404 for a hidden machine, as for a missing one), and no answer names one."""
    from forgeyard.api import deployments as api_deployments

    # Try it sends its request to the replica's address (a documentation address here): answered at once instead.
    monkeypatch.setattr(api_deployments, "_post", lambda *a, **k: (200, {"choices": [{"message": {"content": "hi"}}]}))
    n, d = marked.nodes, marked.deps
    base = {"model": "qwen3-1.7b-gguf", "recipe": "llama-cpp", "params": {"gpus": 0, "threads": 2}, "wait": True}
    for who, c in marked.people.items():
        def call(method, url, expect=None, **kw):
            r = c.request(method, url, **kw)
            assert r.status_code < 500, (who, method, url, r.text[:300])
            if expect is not None:
                assert r.status_code in expect, (who, method, url, r.status_code, r.text[:300])
            assert_clean(who, marked, f"{method} {url}", r)
            return r

        hidden = [k for k in MARK if k not in SEES[who]]
        for k in MARK:
            ok = None if k in SEES[who] else (403, 404)
            call("POST", "/api/deployments/estimate", json={**base, "name": f"e-{k}", "machine_id": n[k]}, expect=ok)
            call("POST", "/api/deployments/estimate", json={**base, "name": f"e-{k}"})
            call("POST", f"/api/machines/{n[k]}/cache/remove", json={"key": "nope"})
            call("POST", f"/api/machines/{n[k]}/cache/remove-partial")
            call("POST", "/api/downloads", json={"model_id": 1, "machine_ids": [n[k]]}, expect=ok and (403, 404))
            call("POST", "/api/recipes/llama-cpp/trials", json={"model": "qwen3-1.7b-gguf", "machine_id": n[k],
                                                                "dry_run": True}, expect=ok and (403, 404))
        for k in hidden:
            call("POST", "/api/deployments", json={**base, "name": f"new-{who}-{k}", "machine_id": n[k]},
                 expect=(403, 404))
        for k, dep in d.items():
            call("PATCH", f"/api/deployments/{dep}", json={"dry_run": True, "replicas": 2})
            call("PATCH", f"/api/deployments/{dep}", json={"dry_run": True, "machine_id": n["b"]})
            call("POST", f"/api/deployments/{dep}/try", json={})
            call("POST", f"/api/deployments/{dep}/stop")
            call("POST", f"/api/deployments/{dep}/start")
        for t in _values(marked)["trial_id"]:
            call("POST", f"/api/engine-trials/{t}/cancel")
        for dl in _values(marked)["download_id"]:
            call("POST", f"/api/downloads/{dl}/cancel")
        for k, dep in d.items():
            if who == "pu" or (who == "pool" and k != "x") or (who == "opa" and k == "b"):
                call("DELETE", f"/api/deployments/{dep}", expect=(403, 404))


# ------------------------------------------------------------------ the upgrade, placement, assigning machines
def _sql(stmt: str, **params):
    from sqlalchemy import text

    from forgeyard.db import get_engine

    with get_engine().begin() as conn:
        return conn.execute(text(stmt), params).fetchall() if stmt.lstrip().upper().startswith("SELECT") else \
            conn.execute(text(stmt), params)


def test_fy_team_016_an_operator_from_before_sees_and_deploys_as_before(owner):
    """FY-TEAM-016: migration 0032 makes each install-wide operator a user with pool_operator, and operator in each
    team they were a member of (a manager stays manager); every machine starts in no team. Such an operator then sees
    every machine and deploys on each, without a team and for their team, as before; a plain user sees none. Down
    again: an install-wide operator, the team roles members again; up again: the same."""
    from alembic import command

    from forgeyard.db import get_engine
    from forgeyard.migrate import alembic_config, upgrade

    seed_catalog()
    nodes = [make_node(f"box-{i}", features=MODELS) for i in range(3)]
    assert owner.post("/api/teams", json={"name": "ml"}).status_code == 201
    for name in ("ola", "oli", "uwe"):
        add_user(owner, name)
    for name, role in (("ola", "member"), ("oli", "manager"), ("uwe", "member")):
        assert owner.put(f"/api/teams/ml/members/{name}", json={"role": role}).status_code == 200
    with server_stopped(owner):
        cfg = alembic_config()
        with get_engine().begin() as conn:
            cfg.attributes["connection"] = conn
            command.downgrade(cfg, "0031_backup_runs")
        _sql("UPDATE users SET role = 'operator' WHERE username IN ('ola', 'oli')")
        upgrade()
    rows = _sql("SELECT u.username, u.role, u.pool_operator, m.role FROM users u JOIN team_members m ON m.user_id = u.id "
                "ORDER BY u.username")
    assert sorted((a, b, bool(c), d) for a, b, c, d in rows) == [("ola", "user", True, "operator"),
                                                                 ("oli", "user", True, "manager"),
                                                                 ("uwe", "user", False, "member")]
    ola, uwe = sign_in(owner, "ola", PW), sign_in(owner, "uwe", PW)
    admin_view = [m["name"] for m in owner.get("/api/machines").json()["machines"]]
    assert [m["name"] for m in ola.get("/api/machines").json()["machines"]] == admin_view == ["box-0", "box-1", "box-2"]
    assert uwe.get("/api/machines").json()["machines"] == []
    body = {"model": "qwen3-1.7b-gguf", "recipe": "llama-cpp", "params": {"gpus": 0, "threads": 2}}
    for nid in nodes:
        for team in (None, "ml"):
            r = ola.post("/api/deployments/estimate", json={**body, "name": "x", "machine_id": nid, "team": team})
            assert r.status_code == 200 and r.json()["placement"]["fits"], r.text
    assert deploy(ola, "mine", **{**body, "team": "ml"}, wait=True)["deployment"]["team"]["name"] == "ml"
    assert deploy(uwe, "not-mine", **body, status=403, wait=True)["detail"]["code"] == "forbidden"
    with server_stopped(owner):
        with get_engine().begin() as conn:
            cfg.attributes["connection"] = conn
            command.downgrade(cfg, "0031_backup_runs")
        assert sorted(tuple(r) for r in _sql("SELECT u.username, u.role, m.role FROM users u JOIN team_members m "
                                             "ON m.user_id = u.id")) == [("ola", "operator", "member"),
                                                                        ("oli", "operator", "manager"),
                                                                        ("uwe", "user", "member")]
        upgrade()
    assert [m["name"] for m in sign_in(owner, "ola", PW).get("/api/machines").json()["machines"]] == admin_view


def test_fy_team_017_a_team_with_machines_places_only_there(owner):
    """FY-TEAM-017: once a team has machines its deployments place only on them (a pinned machine outside them is
    refused: not one of its team's machines); a team with none, and a deployment without a team, place anywhere."""
    seed_catalog()
    a, b = make_node("box-a", features=MODELS), make_node("box-b", features=MODELS)
    for t in ("ml", "ops"):
        assert owner.post("/api/teams", json={"name": t}).status_code == 201
    assert owner.put(f"/api/machines/{b}/teams", json={"teams": ["ml"]}).status_code == 200
    body = {"name": "x", "model": "qwen3-1.7b-gguf", "recipe": "llama-cpp", "params": {"gpus": 0, "threads": 2},
            "replicas": 2}

    def where(**kw):
        r = owner.post("/api/deployments/estimate", json={**body, **kw})
        assert r.status_code == 200, r.text
        return r.json()["placement"]

    assert {p["machine"] for p in where(team="ml")["placed"]} == {"box-b"}
    assert [m["name"] for m in where(team="ml")["machines"]] == ["box-b"]
    assert {p["machine"] for p in where(team="ops")["placed"]} == {"box-a", "box-b"}
    assert {p["machine"] for p in where()["placed"]} == {"box-a", "box-b"}
    pinned = where(team="ml", machine_id=a, replicas=1)
    assert not pinned["fits"] and pinned["machines"][0]["reason"] == "not one of its team's machines"
    created = deploy(owner, "held", **{k: v for k, v in body.items() if k != "name"}, team="ml", wait=True)
    reps = owner.get(f"/api/deployments/{created['deployment']['id']}").json()["deployment"]["workload"]["replica_list"]
    assert {r["machine"]["name"] for r in reps if r["machine"]} <= {"box-b"}


def test_fy_team_018_admins_put_machines_in_teams(owner):
    """FY-TEAM-018: only admins put a machine in teams (any number; [] for none), audited as machine.teams_changed;
    an unknown team is 404; the team page lists its machines to admins and its operators, not to plain members;
    Setup health says which machines are in no team while teams exist."""
    a = make_node("box-a")
    make_node("box-b")
    assert not any(f["id"] == "machines-in-no-team" for f in owner.get("/api/advisor").json()["findings"])
    for t in ("ml", "ops"):
        assert owner.post("/api/teams", json={"name": t}).status_code == 201
    found = next(f for f in owner.get("/api/advisor").json()["findings"] if f["id"] == "machines-in-no-team")
    assert "box-a" in found["detail"] and "box-b" in found["detail"]
    for name, role in (("ola", "operator"), ("max", "member")):
        add_user(owner, name)
        assert owner.put(f"/api/teams/ml/members/{name}", json={"role": role}).status_code == 200
    ola, mx = sign_in(owner, "ola", PW), sign_in(owner, "max", PW)
    assert ola.put(f"/api/machines/{a}/teams", json={"teams": ["ml"]}).status_code == 403
    r = owner.put(f"/api/machines/{a}/teams", json={"teams": ["nope"]})
    assert r.status_code == 404 and r.json()["detail"]["code"] == "team_not_found"
    r = owner.put(f"/api/machines/{a}/teams", json={"teams": ["ops", "ml"]})
    assert r.status_code == 200 and [t["name"] for t in r.json()["machine"]["teams"]] == ["ml", "ops"]
    ev = owner.get("/api/audit?action=machine.teams_changed").json()["events"][0]
    assert ev["detail"]["before"] == [] and ev["detail"]["after"] == ["ml", "ops"]
    assert [m["name"] for m in owner.get("/api/teams/ml").json()["team"]["machine_list"]] == ["box-a"]
    assert [m["name"] for m in ola.get("/api/teams/ml").json()["team"]["machine_list"]] == ["box-a"]
    assert mx.get("/api/teams/ml").json()["team"]["machine_list"] is None
    # ola sees box-a (team ml) and box-b (no team), with only the team names ola is in; no addresses.
    seen = {m["name"]: m for m in ola.get("/api/machines").json()["machines"]}
    assert set(seen) == {"box-a", "box-b"} and [t["name"] for t in seen["box-a"]["teams"]] == ["ml"]
    assert seen["box-a"]["ip"] is None and seen["box-a"]["hostname"] is None
    assert mx.get("/api/machines").json()["machines"] == []
    found = next(f for f in owner.get("/api/advisor").json()["findings"] if f["id"] == "machines-in-no-team")
    assert "box-b" in found["detail"] and "box-a" not in found["detail"]
    assert owner.put(f"/api/machines/{a}/teams", json={"teams": []}).status_code == 200
    assert ola.get("/api/teams/ml").json()["team"]["machine_list"] == []


def test_fy_team_019_a_teams_operators_manage_its_deployments(owner):
    """FY-TEAM-019: a team's operators (and managers) deploy for it, and stop, start, change (the engine's extra
    arguments too) and delete its deployments; not another team's (403), not with a machine they do not see (404
    machine_not_found; a team they are not in: 404 team_not_found); a plain member does none of it. Install-wide roles are admin and user only."""
    seed_catalog()
    a, b = make_node("box-a", features=MODELS), make_node("box-b", features=MODELS)
    for t in ("ml", "ops"):
        assert owner.post("/api/teams", json={"name": t}).status_code == 201
    assert owner.put(f"/api/machines/{a}/teams", json={"teams": ["ml"]}).status_code == 200
    assert owner.put(f"/api/machines/{b}/teams", json={"teams": ["ops"]}).status_code == 200
    for name, role in (("ola", "operator"), ("max", "member")):
        add_user(owner, name)
        assert owner.put(f"/api/teams/ml/members/{name}", json={"role": role}).status_code == 200
    assert owner.post("/api/users", json={"username": "op", "role": "operator"}).status_code == 422
    ola, mx = sign_in(owner, "ola", PW), sign_in(owner, "max", PW)
    body = {"model": "qwen3-1.7b-gguf", "recipe": "llama-cpp", "params": {"gpus": 0, "threads": 2}, "wait": True}
    assert deploy(ola, "x1", **body, team="ops", status=404)["detail"]["code"] == "team_not_found"   # not in it
    assert owner.put("/api/teams/ops/members/ola", json={"role": "member"}).status_code == 200
    assert deploy(ola, "x1", **body, team="ops", status=403)["detail"]["code"] == "not_team_operator"
    assert deploy(ola, "x2", **body, team="ml", machine_id=b, status=404)["detail"]["code"] == "machine_not_found"
    assert deploy(mx, "x3", **body, team="ml", status=403)["detail"]["code"] == "forbidden"
    mine = deploy(ola, "mine", **body, team="ml")["deployment"]["id"]
    theirs = deploy(owner, "theirs", **body, team="ops")["deployment"]["id"]
    r = ola.patch(f"/api/deployments/{mine}", json={"params": {"extra_args": ["--foo"]}, "wait": True})
    assert r.status_code == 200 and r.json()["deployment"]["params"]["extra_args"] == ["--foo"]
    assert ola.patch(f"/api/deployments/{mine}", json={"team": "ops"}).json()["detail"]["code"] == "not_team_operator"
    for path in ("stop", "start"):
        assert ola.post(f"/api/deployments/{theirs}/{path}").status_code == 403
        assert mx.post(f"/api/deployments/{mine}/{path}").status_code == 403
    assert ola.post(f"/api/deployments/{mine}/stop").status_code == 200
    assert ola.delete(f"/api/deployments/{theirs}").status_code == 403
    assert ola.delete(f"/api/deployments/{mine}").status_code == 200
