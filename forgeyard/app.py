"""The FastAPI application: API routes, request guards and the web UI."""

from __future__ import annotations

import asyncio
import contextlib
import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles

from forgeyard import __version__, extensions, serverlock, settings_check, webbuild
from forgeyard.api import (
    advisor as advisor_api,
    audit_log,
    auth,
    backups as backups_api,
    batches as batches_api,
    budgets,
    deployments,
    downloads,
    engine_updates,
    gateway,
    guide,
    install,
    keys,
    machines,
    metrics as metrics_api,
    mfa as mfa_api,
    models,
    notify as notify_api,
    onboarding,
    passthrough,
    prices,
    providers,
    requests as requests_api,
    routing,
    secret_key as secret_key_api,
    sso as sso_api,
    teams as teams_api,
    tls as tls_api,
    training as training_api,
    trials as trials_api,
    users,
    workloads,
)
from forgeyard.api.deps import Caller, current
from forgeyard.backup import runs as backup_runs, state as backup_state
from forgeyard.bootstrap import bootstrap
from forgeyard.config import get_settings
from forgeyard.db import get_engine, new_session
from forgeyard.gateway import (batches as gateway_batches, batchfiles, budgets as gateway_budgets,
                               egress as gateway_egress, proxy as gateway_proxy, requestlog, videojobs)
from forgeyard.gateway.usage import FLUSH_SECONDS as USAGE_FLUSH_SECONDS, recorder as usage_recorder
from forgeyard.machines import agent_api, imagecopy, liveness, peers, reachability, relay, tunnel, upload
from forgeyard.machines.hub import hub
from forgeyard.machines.protocol import CLOSE_RESTART
from forgeyard.migrate import upgrade
from forgeyard.security import crypto, tls
from forgeyard.security.middleware import GuardMiddleware, WebSocketHostGuard
from forgeyard.models import trials
from forgeyard.training import agentapi as training_agentapi, dispatch as training_dispatch
from forgeyard.notify import sending as notify_sending
from forgeyard.notify import events as notify_events, heartbeat as notify_heartbeat, outbox as notify_outbox
from forgeyard.workloads import autoscale, pins, sleep

STATIC = Path(__file__).with_name("static")
log = logging.getLogger("forgeyard")


def _base_url() -> str:
    s = get_settings()
    scheme = "https" if s.tls_on else "http"
    return s.public_url.rstrip("/") or f"{scheme}://{'localhost' if s.host in ('0.0.0.0', '::') else s.host}:{s.port}"


def check_secret_key() -> None:
    with get_engine().connect() as conn:
        crypto.check_database(conn)


def check_pieces() -> None:
    """1.7.0 (#195): refuse a start whose data folder lacks a piece the database records (forgeyard/backup/state.py)."""
    with get_engine().connect() as conn:
        backup_state.check_pieces(conn)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    check_secret_key()  # before migrations: never make a new key for a database that names one
    check_pieces()      # 1.7.0 (#195): nor a new CA for a database that names one
    # 1.8.0 (#196): on PostgreSQL, one server per database unless an extension shares it (forgeyard/serverlock.py);
    # before the migrations, so two servers never migrate one database at once. Held until the server stops.
    serverlock.lock.claim()
    serverlock.lock.watch()   # #542: a lock connection that ends while the server runs is noticed, the lock taken again
    upgrade()
    check_secret_key()
    db = new_session()
    try:
        backup_state.apply_marker(db)   # 1.7.0 (#195): the first start after `forgeyard restore`
        backup_state.record_ca(db)      # the CA this database belongs with, once
        db.commit()
        backup_state.load(db)           # a restored copy holds notifications and exports until an admin clears it
    finally:
        db.close()
    bootstrap(_base_url())
    settings = get_settings()
    if settings.public_url_upgraded:
        log.warning("PUBLIC_URL says http:// but this server speaks HTTPS: using %s. Change PUBLIC_URL to it.",
                    settings.public_url)
    if not settings.tls_on:
        log.warning("TLS=off: Forgeyard speaks plain HTTP. Only run it like this behind a proxy that terminates "
                    "TLS (docs/https-and-trust.md); admins see a warning while requests arrive over plain HTTP.")
    if not settings.notify_sending:
        log.warning("FORGEYARD_NOTIFY=%s: this server sends no notification, test message or heartbeat ping. Alerts "
                    "are still shown on Notifications.", settings.forgeyard_notify.strip())
    elif settings.notify_value_unknown:
        log.warning("FORGEYARD_NOTIFY=%s is neither on nor off: notifications are sent. To stop them (on a copy of a "
                    "server's data), set FORGEYARD_NOTIFY=off.", settings.forgeyard_notify.strip())
    db = new_session()
    try:
        # Misspelled, ignored or risky settings: logged here, and shown to admins by the setup advisor.
        for problem in settings_check.problems(settings, db=db):
            log.warning("Settings: %s. %s", problem.title, problem.detail)
        liveness.mark_all_offline(db)  # no agent is connected to a server that just started
        requestlog.current.refresh(db)  # 1.6.3 (#40): the request log's settings, kept in memory
    finally:
        db.close()
    pins.load_at_start()  # 1.5.2 (#95): the recorded ids of engine copies' images, beside the committed lock file
    trials.sweep_at_start()  # 1.5.2 (#95): a trial that ran when the server stopped is over; its deployment goes
    sweeper = asyncio.create_task(liveness.run_forever())
    usage_writer = asyncio.create_task(usage_recorder.run_forever(USAGE_FLUSH_SECONDS))
    renewer = asyncio.create_task(tls.live.run_forever())  # does nothing unless the server listens with TLS
    alerts = asyncio.create_task(gateway_budgets.ledger.run_forever(USAGE_FLUSH_SECONDS))
    videos = asyncio.create_task(videojobs.run_forever())  # follows /v1/videos jobs, expires their results (1.3)
    sleep.idle.server_started()  # 1.5.0 (#37): idle times count from this start at the earliest
    sleeper = asyncio.create_task(sleep.run_forever())  # puts deployments nobody uses to sleep, when asked to
    scaler = asyncio.create_task(autoscale.run_forever())  # 1.5.0: automatic replicas follow the gateway's load
    trial_runs = asyncio.create_task(trials.run_forever())  # 1.5.2 (#95): engine trials move on
    training_runs = asyncio.create_task(training_dispatch.run_forever())  # 1.8.1 (#577): training jobs placed, followed
    request_prune = asyncio.create_task(requestlog.prune_forever())  # 1.6.3 (#40): rows past the retention go hourly
    batch_prune = asyncio.create_task(batchfiles.prune_forever())  # 1.6.6 (#192): expired batch files go hourly
    # 1.6.6 (#192): batches run on spare local slots; those in progress when the server stopped go on
    batch_runs = asyncio.create_task(gateway_batches.run_forever())
    # 1.6.4 (#191): notifications that are due go out; the sent log keeps 30 days. Nothing is due without a channel.
    notify_sender = asyncio.create_task(notify_outbox.run_forever())
    notify_prune = asyncio.create_task(notify_outbox.prune_forever())
    # 1.6.4 PR 2: alerts worked out every 15 s (with or without a channel since 1.8.2, #479); waits count from 3 minutes
    # after this start at the earliest, since every machine is offline until its agent reconnects.
    notify_events.server_started()
    notify_evaluator = asyncio.create_task(notify_events.run_forever())
    # 1.6.10 (#437): whether the server reaches each ready replica on the port the gateway dials
    reach = asyncio.create_task(reachability.run_forever())
    # 1.7.0 (#195): the backup schedule (nothing runs until an admin sets a backup passphrase)
    backups = asyncio.create_task(backup_runs.run_forever())
    # 1.6.3 (#40): an extension's jobs (exporters, checkpoints); none without one
    jobs = [asyncio.create_task(extensions.run_background(fn, seconds, fn in extensions.registry.leader_only_jobs))
            for fn, seconds in extensions.registry.background_jobs]
    # 1.6.4 PR 3: the outbound heartbeat pings an admin's URL every 60 s only while every loop above still runs and
    # the alert evaluator and the sender keep finishing rounds (forgeyard/notify/heartbeat.py). No URL: nothing sent.
    loops = {"liveness": sweeper, "usage": usage_writer, "tls": renewer, "budget alerts": alerts, "videos": videos,
             "sleep": sleeper, "autoscale": scaler, "trials": trial_runs, "training": training_runs, "request log": request_prune,
             "batch files": batch_prune, "batches": batch_runs,
             "notifications sender": notify_sender, "notifications prune": notify_prune, "alerts": notify_evaluator,
             "replica reachability": reach, "backups": backups,
             **{f"extension job {i + 1}": job for i, job in enumerate(jobs)}}
    notify_heartbeat.watch(loops)
    pinger = asyncio.create_task(notify_heartbeat.run_forever())
    try:
        yield
    finally:
        hub.close_all(CLOSE_RESTART, "server restarting")  # agents reconnect on their own
        for task in (sweeper, usage_writer, renewer, alerts, videos, sleeper, scaler, trial_runs, training_runs, request_prune, batch_prune,
                     batch_runs, notify_sender, notify_prune, notify_evaluator, reach, backups, pinger, *jobs):
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task
        await gateway_proxy.close_client()
        await gateway_egress.close_client()
        try:
            await asyncio.to_thread(gateway_budgets.flush_shared)  # 1.8.0 (#196): settlements a budget store holds
        except Exception:
            log.exception("Writing the budget store's settlements on shutdown failed")
        try:
            await asyncio.to_thread(usage_recorder.flush)  # what was counted since the last write
        except Exception:
            log.exception("Writing gateway usage on shutdown failed")
        try:
            await asyncio.to_thread(requestlog.write)  # 1.6.3 (#40): the request log's queue, after the usage
        except Exception:
            log.exception("Writing the request log on shutdown failed")
        try:
            await asyncio.to_thread(gateway_budgets.ledger.write_estimated)  # spend counted at reservations (#172)
        except Exception:
            log.exception("Writing the spend counted at reservations on shutdown failed")
        try:
            await asyncio.to_thread(gateway_budgets.ledger.write_alerts)
        except Exception:
            log.exception("Writing budget alerts on shutdown failed")
        extensions.registry.server_stopping()   # 1.8.0 (#196): an extension hands over what it holds (a lease)
        serverlock.lock.release()


def create_app() -> FastAPI:
    # 1.6.1 (#190): installed extensions (forgeyard/extensions.py); one built for another version stops the start here.
    ext = extensions.load()
    # 1.6.5: no Swagger UI page (/api/docs). It loaded its script from a CDN onto the console's origin, where it ran
    # with the signed-in admin's session; nothing linked to it. The schema stays at /api/openapi.json.
    app = FastAPI(title="Forgeyard", version=__version__, lifespan=lifespan,
                  docs_url=None, redoc_url=None, openapi_url="/api/openapi.json")
    app.add_middleware(GuardMiddleware)
    app.add_middleware(WebSocketHostGuard)
    # 1.6.3 (#40): outermost, so every /v1 answer carries X-Request-Id (the guards' 421 and 429 too).
    app.add_middleware(requestlog.RequestIds)

    @app.exception_handler(HTTPException)
    async def _http_error(_request: Request, exc: HTTPException):
        headers = dict(exc.headers or {})
        if isinstance(exc.detail, dict) and exc.detail.get("retry_after"):
            headers["Retry-After"] = str(exc.detail["retry_after"])
        return JSONResponse({"detail": exc.detail}, status_code=exc.status_code, headers=headers)

    @app.get("/api/health")
    def health():
        return {"ok": True, "version": __version__}

    @app.get("/api/info")
    def info(_: Caller = Depends(current)):
        """The edition and what extensions add (1.6.1, #190): the console shows an extension's pages only for the
        features listed here. Without an extension: the community edition, no features. Also the version and the
        built console's id (1.6.4), which the console compares with its own every 5 minutes."""
        return {"version": __version__, "edition": ext.edition, "features": list(ext.feature_names),
                "audit_actions": list(ext.audit_prefixes),
                # 1.6.4 PR 3: the built console's id (forgeyard/webbuild.py); a console that loaded another one shows
                # "Forgeyard was updated". None without a built console.
                "build": webbuild.build_id(STATIC / "index.html"),
                # 1.6.4 (#191): False with FORGEYARD_NOTIFY=off: no notification or heartbeat ping goes out (a copy of
                # a server's data); the console says so on Notifications.
                "notify_sending": notify_sending(),
                # 1.7.0 (#195): a restored copy whose notifications and exports are held until an admin clears it.
                "outbound_held": backup_state.outbound_held()}

    app.include_router(auth.router)
    app.include_router(mfa_api.router)
    app.include_router(sso_api.router)
    app.include_router(sso_api.admin)
    app.include_router(users.router)
    app.include_router(teams_api.router)
    app.include_router(audit_log.router)
    app.include_router(requests_api.router)
    app.include_router(batches_api.router)
    app.include_router(notify_api.router)
    app.include_router(backups_api.router)
    app.include_router(machines.router)
    app.include_router(workloads.router)
    app.include_router(models.router)
    app.include_router(engine_updates.router)
    app.include_router(trials_api.router)
    app.include_router(deployments.router)
    app.include_router(training_api.router)
    app.include_router(downloads.router)
    app.include_router(keys.router)
    app.include_router(budgets.router)
    app.include_router(providers.router)
    app.include_router(prices.router)
    app.include_router(routing.router)
    app.include_router(onboarding.router)
    app.include_router(advisor_api.router)
    app.include_router(tls_api.router)
    app.include_router(secret_key_api.router)
    app.include_router(gateway.console)
    app.include_router(gateway.router)
    app.include_router(passthrough.router)  # /x/: 410 since 1.5.3 (#89, forgeyard/removed.py)
    app.include_router(agent_api.router)
    app.include_router(tunnel.router)
    app.include_router(relay.router)
    app.include_router(training_agentapi.router)   # 1.8.1 (#577): a training replica's dataset files
    app.include_router(peers.router)
    app.include_router(upload.router)
    app.include_router(imagecopy.router)
    app.include_router(install.router)
    app.include_router(guide.router)
    app.include_router(metrics_api.router)  # GET /metrics (1.4.5, #165), before the web UI's catch-all
    for router in ext.routers:  # 1.6.1 (#190): after the community routes, which they cannot replace
        app.include_router(router)

    @app.api_route("/api/{rest:path}", methods=["GET", "POST", "PUT", "PATCH", "DELETE"], include_in_schema=False)
    def api_not_found(rest: str):
        return JSONResponse({"detail": {"code": "not_found", "message": "No such API route."}}, status_code=404)

    if (STATIC / "assets").is_dir():
        app.mount("/assets", StaticFiles(directory=STATIC / "assets"), name="assets")

    @app.get("/{path:path}", include_in_schema=False)
    def spa(path: str):
        candidate = (STATIC / path).resolve()
        if path and candidate.is_file() and STATIC.resolve() in candidate.parents:
            return FileResponse(candidate)
        index = STATIC / "index.html"
        if index.is_file():
            # The shell is tiny and changes with every build: never cache it.
            return FileResponse(index, headers={"Cache-Control": "no-cache"})
        return PlainTextResponse("The web UI is not built. Run: cd web && npm ci && npm run build", status_code=503)

    return app
