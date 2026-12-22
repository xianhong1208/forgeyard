"""The teams group of scripts/accept_all.py (1.6.1, #190): teams end to end on a real server with real machines.

It makes two teams (accept-<run>-team with a manager and a member, accept-<run>-team2 with a manager of its own) and
checks, in this order:

1. people: a manager adds a person as a member, not as a manager (403 admins_only); a member adds nobody
   (403 not_team_manager);
2. a team key: the manager makes it (a member gets 403 not_team_manager, another team's manager 404 team_not_found);
   it belongs to the team, not to a person;
3. a team-owned deployment (Qwen3-0.6B on vLLM, sharing a card, on --gpu-machine; without one, the CPU model of
   the models group on --cpu-machine): the team key gets an answer from its replica; the request log row and the
   usage name the team;
4. GPU hours (only with --gpu-machine): the team's GPU time grows like the elapsed time of a measured window, weighted
   by the replica's share of the card; the manager sees the team's GPU hours, a member (403 not_team_manager),
   another team's manager (404 team_not_found) and the manager without team= (403 forbidden) do not;
5. the deployment: a member and another team's manager may not stop or change it (403 forbidden); the manager may
   change its engine arguments (1.7.1, #465: a manager can do what the team's operators can; checked with dry_run, so
   nothing restarts) but may not move it to a team it is not in (404 team_not_found); it changes a gateway setting,
   stops it (its GPU hours stop growing) and starts it again (the team key is answered again);
6. with --cloud-provider (an outside, priced one): a team key allowed to use the cloud makes one request to the
   provider (TEAM_CLOUD_PROMPT) through a cloud-only route; it counts to the team's budget and to no person's; the
   team gets a budget just above that spend, the next request is refused (402 budget_exhausted,
   X-Forgeyard-Budget-Exhausted: team), the audit log has budget.warning and budget.exhausted with scope team once
   each, and GET /api/budgets shows the team at "warning" (its manager sees it too). These are real alerts: a channel
   that takes budget alerts gets them;
7. the console's Teams pages (/teams and the team's page) as an admin and as the manager, with the console group's
   walker: the tab title, no errors, no sideways scroll at 1440, 1100, 900 and 390 px; screenshots in --shots;
8. the team key outlives its maker: removed from the team, then deleted, the key still gets answers; the team cannot
   be deleted while the key works (409 team_has_keys) nor while the deployment is its (409 team_has_deployments); the
   key revoked gets 401 revoked_api_key.

Everything it makes is removed at the end with the run's cleanup (keys before the deployment before the teams).
The enterprise edition's quotas (402 quota_exhausted, the GPU-hour cap) are not checked here: the community edition
has none.
"""

from __future__ import annotations

import sys
import time
from pathlib import Path
from typing import Optional

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import accept_all as A  # noqa: E402

# The GPU model (accept_scale.py's, so the catalog entry and the machine's cache are shared): small, on a share of
# a card, so GPU hours are weighted by that share.
GPU_SPEC = {"key": "team-gpu", "device": "gpu", "model": "accept-qwen3-0.6b", "source": "hf://Qwen/Qwen3-0.6B",
            "task": "chat", "recipe": "vllm", "params": {"context": 4096, "concurrency": 4, "share": "vram"}}
CPU_SPEC = {**A.MODELS[0], "key": "team-cpu"}
# How long the GPU-hours window is. The server adds each counted replica's time on every usage write (every 5 s) and
# before the Usage page reads; a reading can miss at most one interval at each end of the window.
GPU_WINDOW = 90.0
GPU_SLACK = 12.0          # timing: two 5 s write intervals (one at each end of the window) plus 2 s for the requests
STOP_SETTLE = 8.0         # timing: more than one 5 s write after the stop is confirmed, so the last count is in
STOP_WATCH = 12.0         # timing: two more writes in which a stopped replica must add nothing
ROW_WAIT = 30.0           # the usage and request log rows are written every 5 s
# The only text this group sends to a cloud provider, in the one request that reaches it.
TEAM_CLOUD_PROMPT = "Reply with one word: ok."
TEAM_PAGES_WIDTHS = (1440, 390)


class Teams:
    def __init__(self, run):
        self.run = run
        self.c = run.admin
        self.a = run.args
        self.team = ""
        self.team_id = 0
        self.team2 = ""
        self.mgr: dict = {}
        self.member: dict = {}
        self.other: dict = {}
        self.dep: Optional[dict] = None
        self.gpu = False
        self.key: Optional[dict] = None
        self.model = ""
        self.made: list[str] = []      # the team keys made (ids), revoked before the team's deletion is tried

    # ---------------------------------------------------------------- helpers
    def make_team(self, what: str, title: str) -> dict:
        name = self.run.name(what)
        t = self.c.ok("POST", "/api/teams", {"name": name, "title": title})["team"]
        self.run.cleanup.add(f"team {name}", A.delete, self.c, f"/api/teams/{name}")
        return t

    def team_key(self, client: A.Client, what: str, team: str, **body) -> A.Resp:
        """POST /api/keys for a team as `client`; one that was made is revoked at the end by the admin (its maker may be
        gone by then)."""
        r = client.request("POST", "/api/keys", {"name": self.run.name(what), "team": team, **body})
        if r.status == 201:
            k = r.data["api_key"]
            self.made.append(k["id"])
            self.run.cleanup.add(f"API key {k['name']}", self.run._revoke_key, self.c, k["id"])
        return r

    def chat(self, key: str, model: Optional[str] = None, max_tokens: int = 8, text: str = "Hi") -> A.Resp:
        return A.post_v1(self.run, key, "chat/completions", A.chat_body(model or self.model, text, max_tokens=max_tokens))

    def team_gpu_ms(self, client: Optional[A.Client] = None) -> tuple[A.Resp, Optional[float]]:
        r = (client or self.c).request("GET", f"/api/usage/gpu?days=1&group=team&team={self.team}")
        return r, (float(((r.data or {}).get("total") or {}).get("gpu_ms") or 0) if r.status == 200 else None)

    def replicas(self) -> list[dict]:
        d = self.c.ok("GET", f"/api/deployments/{self.dep['id']}")["deployment"]
        return [x for x in d["workload"]["replica_list"] if not x.get("final")]

    # ---------------------------------------------------------------- 1. people
    def people(self) -> None:
        run, c = self.run, self.c
        self.mgr = run.new_user("team-manager")
        self.member = run.new_user("team-member")
        self.other = run.new_user("team2-manager")
        t = self.make_team("team", "Accept team")
        self.team, self.team_id = t["name"], t["id"]
        self.team2 = self.make_team("team2", "Accept team two")["name"]
        c.ok("PUT", f"/api/teams/{self.team}/members/{self.mgr['name']}", {"role": "manager"})
        c.ok("PUT", f"/api/teams/{self.team2}/members/{self.other['name']}", {"role": "manager"})
        r = self.mgr["client"].request("PUT", f"/api/teams/{self.team}/members/{self.member['name']}", {"role": "member"})
        run.check("a team's manager adds a person as a member", r.status == 200, f"{r.status} {r.code()}")
        r = self.mgr["client"].request("PUT", f"/api/teams/{self.team}/members/{self.member['name']}", {"role": "manager"})
        run.check("…but not as a manager: 403 admins_only", r.status == 403 and r.code() == "admins_only",
                  f"{r.status} {r.code()}")
        r = self.member["client"].request("PUT", f"/api/teams/{self.team}/members/{self.other['name']}", {"role": "member"})
        run.check("a member who is not a manager adds nobody: 403 not_team_manager",
                  r.status == 403 and r.code() == "not_team_manager", f"{r.status} {r.code()}")
        t = c.ok("GET", f"/api/teams/{self.team}")["team"]
        roles = {m["username"]: m["role"] for m in t.get("member_list") or []}
        run.check("the team's page lists its manager and its member",
                  roles == {self.mgr["name"]: "manager", self.member["name"]: "member"}, f"{roles}")
        r = self.other["client"].request("GET", f"/api/teams/{self.team}")
        run.check("someone outside the team gets 404 for its page", r.status == 404, f"{r.status} {r.code()}")

    # ---------------------------------------------------------------- 2. the team key
    def keys(self) -> None:
        run = self.run
        r = self.member["client"].request("POST", "/api/keys", {"name": run.name("member-key"), "team": self.team})
        if r.status == 201:
            run.cleanup.add("API key a member made", run._revoke_key, self.c, r.data["api_key"]["id"])
        run.check("a member who is not a manager makes no team key: 403 not_team_manager",
                  r.status == 403 and r.code() == "not_team_manager", f"{r.status} {r.code()}")
        r = self.team_key(self.other["client"], "other-key", self.team)
        run.check("another team's manager makes no key for it: 404 team_not_found",
                  r.status == 404 and r.code() == "team_not_found", f"{r.status} {r.code()}")
        r = self.team_key(self.mgr["client"], "team-key", self.team)
        k = (r.data or {}).get("api_key") or {}
        ok = (r.status == 201 and (k.get("team") or {}).get("id") == self.team_id
              and (k.get("user") or {}).get("id") is None and k.get("created_by") == self.mgr["name"])
        run.check("the manager makes a team key: it belongs to the team (no person), made by the manager", ok,
                  f"{r.status} {r.code()}, team {(k.get('team') or {}).get('name')}, user {(k.get('user') or {}).get('id')}, "
                  f"created_by {k.get('created_by')}")
        if r.status != 201:
            raise A.Fail(f"no team key: {r.status} {r.code()}")
        self.key = r.data

    # ---------------------------------------------------------------- 3. the team's deployment
    def deploy(self) -> bool:
        run = self.run
        m, spec = run.machine("gpu"), GPU_SPEC
        if m is None:
            m, spec = run.machine("cpu"), CPU_SPEC
            run.skip("GPU hours of the team's deployment", "no --gpu-machine given")
        if m is None:
            run.skip("the team's deployment", "no --gpu-machine or --cpu-machine given")
            return False
        role = "gpu" if spec is GPU_SPEC else "cpu"
        m = run.fresh_machine(role)
        if m["status"] != "online":
            run.skip("the team's deployment", f"{m['name']} is {m['status']}")
            return False
        A.ensure_model(run, spec)
        got = A.deploy(run, spec["key"], spec, m, extra={"team": self.team})
        if got is None:
            return False
        d0 = got["deployment"]
        run.check("an admin deploys for the team: the deployment names it",
                  (d0.get("team") or {}).get("name") == self.team, f"team {(d0.get('team') or {}).get('name')}")
        try:
            run.wait(d0["name"], lambda: A.dep_poll(run, d0["id"]), self.a.timeout, every=5)
        except A.Fail as e:
            run.not_ready(f"{d0['name']}: ready on {got['where']}", e)
            return False
        run.check(f"{d0['name']}: ready on {got['where']}", True, f"after {A.fmt_seconds(time.monotonic() - got['t0'])}")
        self.dep = self.c.ok("GET", f"/api/deployments/{d0['id']}")["deployment"]
        self.model = self.dep["served_name"]
        self.gpu = spec is GPU_SPEC
        return True

    def answered(self) -> None:
        run = self.run
        r = self.chat(self.key["key"], text="Reply with one word: ready.")
        tgt = A.target_of(r.headers)
        content = (((r.data or {}).get("choices") or [{}])[0].get("message") or {}).get("content") if r.status == 200 else None
        run.check("the team key gets an answer from the team's deployment (a real replica)",
                  r.status == 200 and tgt.startswith(f"local:{self.dep['name']}#") and content is not None,
                  f"{r.status}, {tgt or r.code()}: {str(content)[:40]!r}")
        rid = r.headers.get("x-request-id") or ""
        settings = self.c.ok("GET", "/api/requests/settings")["settings"]
        if not settings.get("enabled"):
            run.skip("the team key's request log row names the team", "the request log is off on this server")
        elif not rid:
            run.check("the team key's request log row names the team", False, "the answer had no X-Request-Id")
        else:
            got = A.wait_row(self.mgr["client"], rid, ROW_WAIT)
            row = (got.data or {}).get("request") or {}
            run.check("the team key's request log row names the team and no person (the manager finds it)",
                      got.status == 200 and (row.get("team") or {}).get("id") == self.team_id
                      and (row.get("key") or {}).get("id") == self.key["api_key"]["id"]
                      and not (row.get("user") or {}).get("id")
                      and (row.get("deployment") or {}).get("id") == self.dep["id"],
                      f"{got.status}, team {(row.get('team') or {}).get('name')}, user {(row.get('user') or {}).get('id')}, "
                      f"deployment {(row.get('deployment') or {}).get('id')}")
        deadline = time.monotonic() + ROW_WAIT
        while True:
            u = self.mgr["client"].request("GET", f"/api/usage?days=1&group=key&team={self.team}")
            rows = (u.data or {}).get("rows") or [] if u.status == 200 else []
            mine = [x for x in rows if str(x.get("name", "")).startswith(self.key["api_key"]["name"])]
            if (mine and (mine[0].get("requests") or 0) >= 1) or time.monotonic() > deadline:
                break
            time.sleep(2)
        run.check("the team's usage (its manager, team=) has the team key's request",
                  u.status == 200 and mine and (mine[0].get("requests") or 0) >= 1
                  and ((u.data or {}).get("team") or {}).get("id") == self.team_id,
                  f"{u.status} {u.code()}, rows {[(x.get('name'), x.get('requests')) for x in rows][:5]}")
        u = self.member["client"].request("GET", f"/api/usage?days=1&team={self.team}")
        run.check("a member who is not a manager does not see the team's usage: 403 not_team_manager",
                  u.status == 403 and u.code() == "not_team_manager", f"{u.status} {u.code()}")

    # ---------------------------------------------------------------- 4. GPU hours
    def gpu_hours(self) -> None:
        run = self.run
        if not self.gpu:
            return
        cards = self.dep.get("cards") or []
        weight = sum(min(1.0, (x.get("reserved") or 0) / x["total"]) if x.get("total") else 1.0 for x in cards)
        if not cards or weight <= 0:
            run.check("GPU hours: the deployment shows its card and reservation", False, f"cards {cards}")
            return
        r0, g0 = self.team_gpu_ms()
        t0 = time.monotonic()
        time.sleep(GPU_WINDOW)
        r1, g1 = self.team_gpu_ms()
        elapsed = time.monotonic() - t0
        if g0 is None or g1 is None:
            run.check("GPU hours: the team's GPU time", False, f"{r0.status} {r0.code()}, {r1.status} {r1.code()}")
            return
        got, want = (g1 - g0) / 1000.0, elapsed * weight
        slack = GPU_SLACK * weight
        run.check(f"GPU hours: the team's GPU time grows by the window ({elapsed:.0f} s) times the replica's share of the "
                  f"card ({weight:.3f})", abs(got - want) <= slack,
                  f"{got:.1f} GPU-seconds counted, {want:.1f} expected, tolerance ±{slack:.1f} (two 5 s writes); "
                  f"{g1 / 3_600_000:.4f} GPU hours so far")
        d = self.c.ok("GET", f"/api/deployments/{self.dep['id']}")["deployment"]
        mine = float(((d.get("usage") or {}).get("gpu") or {}).get("gpu_ms") or 0)
        run.check("the deployment's page has this month's GPU hours (all of them the team's)", mine >= g0 and mine > 0,
                  f"deployment {mine / 1000:.1f} GPU-seconds, team {g1 / 1000:.1f}")
        r, _ = self.team_gpu_ms(self.mgr["client"])
        rows = (r.data or {}).get("rows") or []
        run.check("the manager sees the team's GPU hours", r.status == 200 and len(rows) == 1
                  and (rows[0].get("gpu_ms") or 0) > 0, f"{r.status} {r.code()}, {len(rows)} rows")
        r, _ = self.team_gpu_ms(self.member["client"])
        run.check("a member who is not a manager does not: 403 not_team_manager",
                  r.status == 403 and r.code() == "not_team_manager", f"{r.status} {r.code()}")
        r, _ = self.team_gpu_ms(self.other["client"])
        run.check("another team's manager does not: 404 team_not_found",
                  r.status == 404 and r.code() == "team_not_found", f"{r.status} {r.code()}")
        r = self.mgr["client"].request("GET", "/api/usage/gpu?days=1&group=deployment")
        run.check("the manager without team= (every deployment): 403 forbidden",
                  r.status == 403 and r.code() == "forbidden", f"{r.status} {r.code()}")

    # ---------------------------------------------------------------- 5. stop, start, change
    def manage(self) -> None:
        run, dep = self.run, self.dep
        path = f"/api/deployments/{dep['id']}"
        for who, u in (("a member who is not a manager", self.member), ("another team's manager", self.other)):
            r1 = u["client"].request("POST", path + "/stop")
            r2 = u["client"].request("PATCH", path, {"params": {"first_answer_timeout": 91}})
            run.check(f"{who} may not stop or change the team's deployment: 403 forbidden",
                      (r1.status, r1.code(), r2.status, r2.code()) == (403, "forbidden", 403, "forbidden"),
                      f"stop {r1.status} {r1.code()}, change {r2.status} {r2.code()}")
        m = self.mgr["client"]
        # 1.7.1 (#465, decided 2026-12-18): a team's managers and operators edit its deployments, the engine's extra
        # arguments included. dry_run: the answer says what would change, nothing is saved or restarted.
        before = (self.c.ok("GET", path)["deployment"].get("params") or {}).get("extra_args")
        r = m.request("PATCH", path, {"params": {"extra_args": ["--seed", "7"]}, "dry_run": True})
        after = (self.c.ok("GET", path)["deployment"].get("params") or {}).get("extra_args")
        changes = (r.data or {}).get("changes") if isinstance(r.data, dict) else None
        run.check("the manager may change the engine's extra arguments (dry_run: 200, nothing saved)",
                  r.status == 200 and "extra_args" in (changes or {}) and after == before,
                  f"{r.status} {r.code()}, changes {sorted(changes or {})}, extra_args {before} -> {after}")
        r = m.request("PATCH", path, {"team": self.team2})
        run.check("…but not move it to a team it is not in: 404 team_not_found",
                  r.status == 404 and r.code() == "team_not_found", f"{r.status} {r.code()}")
        r = m.request("PATCH", path, {"params": {"first_answer_timeout": 90}})
        now = self.c.ok("GET", path)["deployment"]
        restart = (r.data or {}).get("restart") if isinstance(r.data, dict) else None
        run.check("the manager changes a setting of the team's deployment (first_answer_timeout 90 s, nothing restarts)",
                  r.status == 200 and (now.get("params") or {}).get("first_answer_timeout") == 90 and restart == "none",
                  f"{r.status} {r.code()}, now {(now.get('params') or {}).get('first_answer_timeout')}, restart {restart}")
        r = m.request("POST", path + "/stop")
        run.check("the manager stops it", r.status == 200, f"{r.status} {r.code()}")
        try:
            run.wait(f"{dep['name']} stopping", lambda: (not any(x["state"] not in ("stopped", "exited")
                                                                for x in self.replicas()), "stopping"), 120)
        except A.Fail as e:
            run.check("…and its replica stops", False, str(e))
            return
        r = self.chat(self.key["key"])
        run.check("…and the team key is no longer answered by it (503)", r.status == 503, f"{r.status} {r.code()}")
        if self.gpu:
            time.sleep(STOP_SETTLE)
            _, s0 = self.team_gpu_ms()
            time.sleep(STOP_WATCH)
            _, s1 = self.team_gpu_ms()
            run.check(f"GPU hours stop growing once it is stopped ({STOP_WATCH:.0f} s watched)",
                      s0 is not None and s1 == s0, f"{(s0 or 0) / 1000:.2f} then {(s1 or 0) / 1000:.2f} GPU-seconds")
        r = m.request("POST", path + "/start")
        run.check("the manager starts it again", r.status == 200, f"{r.status} {r.code()}")
        try:
            run.wait(dep["name"], lambda: A.dep_poll(run, dep["id"]), self.a.timeout, every=5)
        except A.Fail as e:
            run.not_ready(f"{dep['name']}: ready again", e)
            return
        r = self.chat(self.key["key"])
        run.check("…and the team key is answered by it again", r.status == 200
                  and A.target_of(r.headers).startswith(f"local:{dep['name']}#"), f"{r.status}, {A.target_of(r.headers)}")

    # ---------------------------------------------------------------- 6. the team's cloud budget
    def budget(self) -> None:
        run, c, a = self.run, self.c, self.a
        if not a.cloud_provider:
            run.skip("the team's cloud budget", "no --cloud-provider given")
            return
        p = next(x for x in c.ok("GET", "/api/providers")["providers"] if x["name"] == a.cloud_provider)
        chat = [m for m in p["models"] if m["api"] == "openai-chat"]
        priced = [m for m in chat if m.get("price_input") is not None and m.get("price_output") is not None]
        if a.cloud_model:
            pm = next((m for m in chat if m["upstream_model"] == a.cloud_model), None)
        else:
            pm = min(priced, key=lambda m: (m["price_output"], m["price_input"])) if priced else None
        if not p.get("external") or not p.get("enabled"):
            run.skip("the team's cloud budget", f"{p['name']} is " + ("inside your network: no budget applies"
                                                                       if not p.get("external") else "turned off"))
            return
        if pm is None or pm.get("price_output") is None:
            run.skip("the team's cloud budget", f"{p['name']} has no priced chat model to use"
                     + (f" named {a.cloud_model}" if a.cloud_model else ""))
            return
        name = run.name("team-cloud")
        route = c.ok("POST", "/api/routes", {"served_name": name, "api": "openai-chat",
                                            "targets": [{"tier": 0, "kind": "provider", "provider_model_id": pm["id"]}]})
        run.cleanup.add(f"route {name}", A.delete, c, f"/api/routes/{route['route']['id']}")
        r = self.team_key(c, "team-cloud", self.team, cloud="on")
        if r.status != 201:
            run.check("an admin makes a team key that may use the cloud", False, f"{r.status} {r.code()}")
            return
        k = r.data

        def spend() -> tuple[dict, dict]:
            b = c.ok("GET", "/api/budgets?everyone=true")
            return (next((t for t in b["teams"] if t["id"] == self.team_id), {}),
                    next((x for x in b["people"] if x["username"] == c.username), {}))

        _, me0 = spend()
        r = A.post_v1(run, k["key"], "chat/completions", A.chat_body(name, TEAM_CLOUD_PROMPT, max_tokens=16))
        run.cloud_calls += 1
        run.check("the team key's request reaches the cloud provider", r.status == 200
                  and A.target_of(r.headers).startswith("provider:"), f"{r.status}, {A.target_of(r.headers) or r.code()}")
        if r.status != 200:
            return
        deadline = time.monotonic() + ROW_WAIT
        while True:
            team, me1 = spend()
            if (team.get("spent_micros") or 0) > 0 or time.monotonic() > deadline:
                break
            time.sleep(2)
        spent = team.get("spent_micros") or 0
        run.check("its cost counts to the team's budget and to no person's (the admin who made the key)",
                  spent > 0 and me1.get("spent_micros") == me0.get("spent_micros"),
                  f"team {spent} micro-USD, the admin {me0.get('spent_micros')} then {me1.get('spent_micros')}")
        budget = A.choose_budget(spent)
        if budget is None:
            run.skip("the team's budget used up: 402 and its alerts", f"the request cost {spent} micro-USD, too little "
                     "to place a budget between 80% and 100% of it")
            return
        before = {e["id"] for e in A.audit_budget_events(run, "team", self.team)}
        c.ok("PATCH", f"/api/teams/{self.team}", {"budget_micros": budget})
        need = A.tokens_for(budget - spent, pm["price_output"]) or 10_000_000
        r1 = A.post_v1(run, k["key"], "chat/completions", A.chat_body(name, "x", max_tokens=need))
        run.check("with the team's budget nearly used up the next request is refused: 402 budget_exhausted, "
                  "X-Forgeyard-Budget-Exhausted: team", r1.status == 402 and r1.code() == "budget_exhausted"
                  and r1.headers.get("x-forgeyard-budget-exhausted") == "team",
                  f"spent {spent} of {budget} micro-USD; {r1.status} {r1.code()}, "
                  f"header {r1.headers.get('x-forgeyard-budget-exhausted')}")
        events: list[dict] = []
        deadline = time.monotonic() + ROW_WAIT
        while time.monotonic() < deadline:
            events = [e for e in A.audit_budget_events(run, "team", self.team) if e["id"] not in before]
            if {e["detail"].get("threshold") for e in events} >= {80, 100}:
                break
            time.sleep(2)
        r2 = A.post_v1(run, k["key"], "chat/completions", A.chat_body(name, "x", max_tokens=need))
        time.sleep(12)   # timing: alerts are written with the usage, every 5 s; two writes and a margin
        events = [e for e in A.audit_budget_events(run, "team", self.team) if e["id"] not in before]
        th = sorted(e["detail"].get("threshold") for e in events)
        run.check("the team's budget alerts once at 80% and once at 100% (audit: budget.warning, budget.exhausted, "
                  "scope team)", r2.status == 402 and th == [80, 100]
                  and {e["action"] for e in events} == {"budget.warning", "budget.exhausted"},
                  f"thresholds {th}, a second refusal {r2.status} {r2.code()}")
        team, _ = spend()
        mine = next((t for t in self.mgr["client"].ok("GET", "/api/budgets").get("teams") or []
                     if t["id"] == self.team_id), {})
        run.check("the Budgets API shows the team's budget at warning (the admin, and its manager)",
                  (team.get("budget_micros"), team.get("spent_micros"), team.get("level")) == (budget, spent, "warning")
                  and (mine.get("budget_micros"), mine.get("level")) == (budget, "warning"),
                  f"admin: {team.get('spent_micros')} of {team.get('budget_micros')}, {team.get('level')}; "
                  f"manager: {mine.get('level')}")

    # ---------------------------------------------------------------- 7. the console's Teams pages
    def pages(self) -> None:
        run, a = self.run, self.a
        try:
            from playwright.sync_api import sync_playwright
        except ImportError:
            run.skip("the console's Teams pages", "Playwright for Python is not installed (run with "
                     "--install-playwright to put it in --venv)")
            return
        shots = Path(a.shots) if a.shots else None
        if shots:
            shots.mkdir(parents=True, exist_ok=True)
        pages = [("/teams", "Teams"), (f"/teams/{self.team}", "Accept team")]
        with sync_playwright() as pw:
            try:
                browser = pw.chromium.launch(executable_path=a.chrome if a.chrome and Path(a.chrome).exists() else None,
                                             args=["--no-sandbox"])
            except Exception as e:  # noqa: BLE001 - no browser here: skip, say why
                run.skip("the console's Teams pages", f"no browser could be started ({str(e).splitlines()[0][:120]}); "
                         "give one with --chrome")
                return
            try:
                for who, username, password in (("admin", a.user, run.password),
                                                ("team-manager", self.mgr["name"], self.mgr["password"])):
                    ctx = browser.new_context(ignore_https_errors=True, viewport={"width": 1440, "height": 900})
                    try:
                        resp = ctx.request.post(a.server + "/api/auth/login",
                                                data={"username": username, "password": password},
                                                headers={"X-Forgeyard": "1"})
                        if resp.status != 200:
                            run.check(f"console: sign in as {who}", False, f"{resp.status}")
                            continue
                        for path, title in pages:
                            A.console_page(run, ctx, who, path, title, shots)
                    finally:
                        ctx.close()
            finally:
                browser.close()

    # ---------------------------------------------------------------- 8. the key outlives its maker
    def outlives(self) -> None:
        run, c = self.run, self.c
        key = self.key["key"]
        r = c.request("DELETE", f"/api/teams/{self.team}/members/{self.mgr['name']}")
        a1 = self.chat(key)
        run.check("the team key keeps working when its maker leaves the team", r.status == 200 and a1.status == 200,
                  f"remove {r.status} {r.code()}; the key {a1.status} {a1.code()}")
        item = next(i for i in run.cleanup.items() if i["label"] == f"user {self.mgr['name']}")
        r = c.request("DELETE", f"/api/users/{self.mgr['id']}")
        if r.status == 200:
            item["done"] = True   # gone: nothing left for the cleanup (its own keys went with it)
        a2 = self.chat(key)
        run.check("…and when its maker is deleted", r.status == 200 and a2.status == 200,
                  f"delete {r.status} {r.code()}; the key {a2.status} {a2.code()}")
        r = c.request("DELETE", f"/api/teams/{self.team}")
        run.check("the team is not deleted while its key works: 409 team_has_keys",
                  r.status == 409 and r.code() == "team_has_keys", f"{r.status} {r.code()}")
        r = c.request("DELETE", f"/api/keys/{self.key['api_key']['id']}")
        a3 = self.chat(key)
        run.check("the team key revoked: 401 revoked_api_key on the next call", r.status == 200 and a3.status == 401
                  and a3.code() == "revoked_api_key", f"revoke {r.status}; the key {a3.status} {a3.code()}")
        for key_id in self.made:
            c.request("DELETE", f"/api/keys/{key_id}")
        if self.dep is not None:
            r = c.request("DELETE", f"/api/teams/{self.team}")
            run.check("…nor while a deployment is the team's: 409 team_has_deployments",
                      r.status == 409 and r.code() == "team_has_deployments", f"{r.status} {r.code()}")


def exercise(run) -> None:
    t = Teams(run)
    t.people()
    t.keys()
    if t.deploy():
        t.answered()
        t.gpu_hours()
        t.manage()
    t.budget()
    t.pages()
    if t.dep is not None:
        t.outlives()
    else:
        run.skip("the team key outlives its maker", "the team's deployment did not start (see above): nothing to "
                 "answer the key")
