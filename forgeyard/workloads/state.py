"""The server's half of reconciliation: what each machine should run, and what its agent says runs.

The database is the desired state. For a machine it is every replica placed there whose
workload should be running and that has not finished (`final`). The agent gets that whole list
(spec + generation) on connect and whenever it changes, and answers with `status` messages; it
never receives commands like "start X", so a lost message or an agent restart cannot leave the
two sides out of step: the next `desired` converges again.
"""

from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from typing import Callable, Optional

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session as DbSession, contains_eager

from forgeyard import __version__
from forgeyard.db import Deployment, Node, Replica, Workload, WorkloadEvent, as_utc, utcnow
from forgeyard.machines import default_network, replica_address
from forgeyard.machines.messages import StatusIn
from forgeyard.machines.protocol import (FEATURE_IMAGE_IDS, FEATURE_MODELS, FEATURE_PREFETCH, FEATURE_REPLICA_GUARD,
                                         FEATURE_REPLICA_KEYS, FEATURE_TRAINING, PROTOCOL_VERSION)
from forgeyard.workloads import images

MAX_EVENTS = 300
# Agent states in which the replica is (or may be) running something.
LIVE_STATES = ("starting", "running", "healthy", "unhealthy")
ENDED_STATES = ("exited", "failed", "stopped")


def event(db: DbSession, workload: Workload, kind: str, message: str, replica: Optional[int] = None) -> None:
    db.add(WorkloadEvent(workload_id=workload.id, kind=kind, message=message[:500], replica=replica, at=utcnow()))
    db.flush()
    count = db.scalar(select(func.count()).select_from(WorkloadEvent).where(WorkloadEvent.workload_id == workload.id))
    if count and count > MAX_EVENTS:
        oldest = db.scalars(select(WorkloadEvent.id).where(WorkloadEvent.workload_id == workload.id)
                            .order_by(WorkloadEvent.id).limit(count - MAX_EVENTS)).all()
        db.execute(delete(WorkloadEvent).where(WorkloadEvent.id.in_(oldest)))


# ------------------------------------------------------------------ desired
def desired_replicas(db: DbSession, node_id: int) -> list[Replica]:
    return list(db.scalars(
        select(Replica).join(Workload)
        .where(Replica.node_id == node_id, Replica.final.is_(False), Workload.desired_state == "running")
        .order_by(Replica.id)).all())


def compat_spec(spec: dict) -> dict:
    """A spec an M2 agent accepts: without the M3 fields at their defaults (its spec model
    forbids unknown fields). Specs that use them are only placed on M3 agents anyway."""
    spec = dict(spec)
    res = dict(spec.get("resources") or {})
    gpus = dict(res.get("gpus") or {})
    if gpus.get("vram") is None and gpus.get("share", "exclusive") == "exclusive":
        gpus.pop("vram", None)
        gpus.pop("share", None)
    if res:
        res["gpus"] = gpus
        spec["resources"] = res
    if spec.get("health") and not spec["health"].get("start_period"):
        spec["health"] = {k: v for k, v in spec["health"].items() if k != "start_period"}
    return spec


def replica_desired(r: Replica, *, models: bool = True, token: Optional[str] = None,
                    key_env: Optional[str] = None, guard: bool = False, image_ids: bool = False) -> dict:
    w = r.workload
    spec = r.spec or w.spec
    out = {"id": r.uid, "workload_id": w.id, "workload": w.name, "ordinal": r.ordinal, "generation": r.generation,
           "kind": w.kind, "spec": spec if models else compat_spec(spec), "gpus": r.gpus or []}
    if r.model:
        out["model"] = dict(r.model, token=token) if token else dict(r.model)
    if r.engine:
        out["engine"] = dict(r.engine)
    if r.secret and (key_env or guard):
        # The engine's internal key (M4): the agent passes it in the environment variable the
        # recipe names, keeps it in memory only, and sends it with its health checks. An agent with
        # the key guard also requires it on the replica's port, on every path (env None: only there).
        out["replica_key"] = {"env": key_env, "value": r.secret}
    if image_ids:
        # Beside the spec, never in it: an agent validates the spec with extra="forbid".
        check = images.check_for(((spec or {}).get("runtime") or {}).get("image"))
        if check is not None:
            out["image_ids"] = check
    return out


def desired_message(db: DbSession, node_id: int, revision: int) -> dict:
    from forgeyard.models.catalog import get_recipe

    node = db.get(Node, node_id)
    features = (node.features or []) if node is not None else []
    models = FEATURE_MODELS in features
    keys = FEATURE_REPLICA_KEYS in features
    guard = keys and FEATURE_REPLICA_GUARD in features
    image_ids = FEATURE_IMAGE_IDS in features
    reps = desired_replicas(db, node_id)
    tokens: dict[int, Optional[str]] = {}
    key_envs: dict[int, Optional[str]] = {}
    ids = {r.workload_id for r in reps if r.model}
    if ids:
        from forgeyard.models import hf_token

        server: Optional[str] = None  # the server's token, read once when a deployment needs it
        for dep in db.scalars(select(Deployment).where(Deployment.workload_id.in_(ids))).all():
            # The deployment's own token, else the server's (1.3.1), and only for Hugging Face models:
            # an https:// GGUF host never gets one.
            hf = dep.model is not None and dep.model.kind == "hf"
            if hf and not dep.hf_token and server is None:
                server = hf_token.get(db) or ""
            tokens[dep.workload_id] = hf_token.choose(dep.hf_token, server if hf else None)
            if keys:
                recipe = get_recipe(db, dep.recipe)
                key_envs[dep.workload_id] = recipe.api_key_env if recipe is not None else None
    if any(r.workload.runtime == "training" and r.model and r.model.get("kind") == "hf" for r in reps):
        from forgeyard.models import hf_token

        server_hf = hf_token.get(db) or None   # 1.8.1 (#577): a training job's base model: the server's token
        for r in reps:
            if r.workload.runtime == "training":
                tokens[r.workload_id] = server_hf
    replicas = [replica_desired(r, models=models, token=tokens.get(r.workload_id), key_env=key_envs.get(r.workload_id),
                                guard=guard, image_ids=image_ids)
                for r in reps]
    if node is not None:
        from forgeyard.machines import relay

        # 1.4 ("relay"): each model and engine block this machine may fetch through the server says so, and one
        # it fetches only through the server carries no token (the server adds its own).
        replicas = [relay.attach(d, node, "replica", r.uid) for d, r in zip(replicas, reps)]
    for d, r in zip(replicas, reps):
        if r.workload.runtime == "training":
            from forgeyard.training import dispatch

            # 1.8.1 (#577): beside a training replica's spec, its job and dataset files. Only a machine with the
            # feature is ever given one (training/dispatch.py places them there).
            block = dispatch.desired_block(db, r)
            if block is not None:
                d["training"] = block
    out = {"v": PROTOCOL_VERSION, "type": "desired", "revision": revision, "replicas": replicas}
    if node is not None and FEATURE_TRAINING in features:
        from forgeyard.training import dispatch

        out["training_jobs"] = dispatch.kept_jobs(db, node.id)   # 1.8.1: the job directories the machine keeps
    from forgeyard.models import enginecache

    out = enginecache.attach(db, node, out, reps)  # 1.5.0: engine compile caches kept between starts
    if node is not None and FEATURE_PREFETCH in features:
        from forgeyard.models import prefetch

        # 1.4: downloads ahead of a deployment, beside the replicas (an agent without "prefetch" gets none).
        out["downloads"] = prefetch.desired(db, node)
    return out


# ------------------------------------------------------------------ status from the agent
def _ts(value: Optional[float]) -> Optional[datetime]:
    if value is None:
        return None
    try:
        return datetime.fromtimestamp(float(value), tz=timezone.utc)
    except (ValueError, OverflowError, OSError):
        return None


def describe(state: str, reason: Optional[str], exit_code: Optional[int], pid: Optional[int]) -> str:
    text = state
    if state == "running" and pid:
        text = f"running (pid {pid})"
    elif state == "exited" and exit_code is not None:
        text = f"exited with code {exit_code}"
    if reason:
        text += f" — {reason}"
    return text


def apply_status(db: DbSession, node: Node, msg: StatusIn) -> bool:
    """Record what the agent reports. Only replicas placed on *this* machine and of the current
    generation are touched: an agent can never change another machine's replicas. Returns True
    when the desired state of this machine changed (a replica finished, or, 1.4, was taken off this
    machine because it could not fetch what it needs here, or a download ahead of a deployment ended)."""
    # Each replica with its workload, in one statement: read apart, a deployment deleted between the two reads left
    # a replica whose workload was None (2026-12-09: AttributeError, the agent's connection closed as bad_message).
    rows = {r.uid: r for r in db.scalars(select(Replica).join(Replica.workload).options(contains_eager(Replica.workload))
                                         .where(Replica.node_id == node.id)).unique().all()}
    now = utcnow()
    from forgeyard.models import prefetch

    if msg.model_cache is not None:
        prefetch.store_cache(db, node, msg.model_cache)
    # 1.4: downloads ahead of a deployment; one that finished leaves the desired list.
    desired_changed = prefetch.apply_status(db, node, msg.downloads)
    for st in msg.replicas:
        r = rows.get(st.id)
        if r is None or st.generation != r.generation:
            continue  # deleted, moved, or an older generation being torn down
        stopping = r.workload.desired_state != "running"
        state = st.state
        if stopping and state not in ENDED_STATES:
            state = "stopping"  # still running until the agent confirms the stop
        before = (r.state, r.reason, r.exit_code)
        r.state = state
        r.reason = st.reason
        r.exit_code = st.exit_code
        r.attempt = st.attempt
        r.restarts = st.restarts
        r.pid = st.pid
        r.container = st.container
        # 1.6.5: the server decides which reported addresses the gateway dials (machines/replica_address.py).
        r.ports = replica_address.decide(node, [p.model_dump() for p in st.ports], r.ports)
        r.started_at = _ts(st.started_at) or r.started_at
        r.finished_at = _ts(st.finished_at) if state in ENDED_STATES or state == "backoff" else None
        if st.log_tail is not None:
            r.log_tail = st.log_tail
        r.download = st.download if state in ("starting", "pending") else None
        default_network.note(r.uid, st.default_network)   # 1.7.1 (#469)
        if r.download is not None:  # 1.4.1: the machine a file comes from, through the server
            from forgeyard.machines.peers import label

            r.download = label(r.download, "replica", r.uid)
        health = (r.spec or r.workload.spec or {}).get("health")
        ready = state == "healthy" or (state == "running" and not health)
        if ready and r.workload.runtime == "training" and not (st.training or {}).get("metrics"):
            # 1.8.1 (#579): a trainer's memory grows until its first step; its reservation counts until it logs one.
            ready = False
        became_ready = ready and r.ready_at is None
        if became_ready:
            r.ready_at = now
            db.info.setdefault("ready_workloads", set()).add(r.workload_id)   # 1.5.0: a wake waiting for it is over
        elif state not in ("healthy", "running", "unhealthy"):
            r.ready_at = None  # its memory is not in use (any more): the reservation counts again
        r.updated_at = now
        if st.final and not r.final and not stopping:
            r.final = True
            desired_changed = True
        progress_only = (before[0] == r.state and st.download is not None
                         and (before[1] or "").startswith(("downloading", "pulling the image")))
        if (r.workload.desired_state in ("stopped", "asleep") and r.reason
                and r.reason.startswith("cancelled: the ") and r.reason.endswith(" was removed")):
            # The agent only sees that the replica is no longer wanted; here it was stopped, not removed.
            r.reason = r.reason.removesuffix(" was removed") + " was stopped"
        if before != (r.state, r.reason, r.exit_code) and not progress_only:
            event(db, r.workload, "state", f"Replica {r.ordinal} on {node.name}: "
                  f"{describe(r.state, r.reason, r.exit_code, r.pid)}", r.ordinal)
        if r.workload.runtime == "training" and st.training is not None:
            from forgeyard.training import dispatch

            # 1.8.1 (#577): metrics, checkpoint, result; a trainer stopped and removed (#656) ended as surely as one
            # that exited, and its last line (the step it stopped on) is stored too
            dispatch.progress(db, r, st.training, final=st.final or state in ENDED_STATES)
        if became_ready and r.workload.runtime == "model":
            from forgeyard.workloads import starts

            starts.ready(db, r, node, st.start, now)  # 1.5.0: how long the start took (events, /metrics)
        if r.workload.runtime == "model":  # (a replica being stopped is "stopping": neither branch)
            from forgeyard.models import reach, scheduler

            if ready:
                reach.seen(node.id, r)  # its engine archive or image is on this machine now
            elif state == "backoff" and before != (r.state, r.reason, r.exit_code) \
                    and scheduler.fetch_failed(db, r, node):
                desired_changed = True  # 1.4: it could not fetch here; it is placed elsewhere
        if state == "backoff":
            from forgeyard.workloads import placement

            # Also when nothing changed: the agent reports a replica stuck there again after it reconnects, the
            # first time its range is known (an agent updated to 1.4.2).
            if placement.out_of_ports(db, r, node):
                desired_changed = True  # 1.4.2: no port of the machine's range is free; placed again or waits
    if msg.full:
        reported = {s.id for s in msg.replicas}
        for r in rows.values():
            if r.uid in reported or r.final:
                continue
            if r.state == "stopping" or (r.workload.desired_state != "running" and r.state != "stopped"):
                r.state, r.reason, r.updated_at, r.pid = "stopped", None, now, None
                r.finished_at = r.finished_at or now
                event(db, r.workload, "state", f"Replica {r.ordinal} on {node.name}: stopped", r.ordinal)
    db.flush()
    return desired_changed


def is_ready(r: Replica) -> bool:
    """Healthy, or running when it has no health check."""
    health = (r.spec or r.workload.spec or {}).get("health")
    return r.state == "healthy" or (r.state == "running" and not health)


# ------------------------------------------------------------------ changes from people
# 1.6.2 (#190): replicas taken off their machine to be placed again (an edit's rolling restart, an offline move, a
# failed download, no free port, the machine removed), by uid (never reused): an extension's placement check is told
# that such a placement adds nothing (forgeyard/extensions.py). Kept in memory, like placement's "where it ran before":
# after a server restart a replica still waiting is asked as a new one.
_replacing: set[str] = set()


def replacing(r: Replica) -> bool:
    """Whether the replica waits to be placed again (True) or to start (False)."""
    return r.uid in _replacing


def forget_replacing(r: Replica) -> None:
    _replacing.discard(r.uid)


def reset_replica(r: Replica, generation: int, *, replacing: bool = False) -> None:
    """Take the replica off its machine, to be placed afresh. `replacing` (1.6.2): it is placed again while its
    deployment keeps running (see _replacing); False (a start, a wake) clears that."""
    if replacing:
        if len(_replacing) > 10_000:
            _replacing.clear()
        _replacing.add(r.uid)
    else:
        _replacing.discard(r.uid)
    r.generation = generation
    r.node_id = None
    r.gpus = []
    r.state = "pending"
    r.reason = None
    r.exit_code = None
    r.attempt = 0
    r.restarts = 0
    r.final = False
    r.pid = None
    r.container = None
    r.ports = []
    r.started_at = None
    r.finished_at = None
    r.spec = None
    r.model = None
    r.engine = None
    r.vram = None
    r.download = None
    r.ready_at = None
    r.secret = None  # the next placement gets a new internal key
    r.updated_at = utcnow()


def stop(db: DbSession, w: Workload, connected, to: str = "stopped") -> set[int]:
    """Ask every replica to stop: stopped by a person, or (1.5.0, `to="asleep"`) asleep because nobody used it
    (forgeyard/workloads/sleep.py). `connected(node)`: its agent takes the stop now (`hub.connected_anywhere`: on any
    server, #546); otherwise the replica's reason says it stops when the agent reconnects. Returns the machines to
    poke."""
    w.desired_state = to
    w.updated_at = utcnow()
    nodes: set[int] = set()
    for r in w.replicas:
        if r.final or r.state == "stopped":
            continue
        if r.node_id is None:
            r.state, r.reason = "stopped", None
        else:
            r.state = "stopping"
            r.reason = None if connected(r.node) else "the machine is offline; it stops when the agent reconnects"
            nodes.add(r.node_id)
        r.updated_at = utcnow()
    return nodes


def unplace_node(db: DbSession, node_id: int, why: str) -> list[Workload]:
    """A machine was revoked or removed: its replicas go back to pending (they are placed again
    elsewhere, or wait with a reason)."""
    touched = []
    for r in db.scalars(select(Replica).where(Replica.node_id == node_id)).all():
        if r.final:
            continue
        w = r.workload
        reset_replica(r, r.generation, replacing=w.desired_state == "running")
        if w.desired_state != "running":
            r.state = "stopped"
        r.reason = why
        event(db, w, "unplaced", f"Replica {r.ordinal}: {why}", r.ordinal)
        touched.append(w)
    db.flush()
    return touched


def unpin_spec(spec: dict) -> dict:
    """The same spec placed automatically: no machine, and cards named on that machine become a count."""
    spec = dict(spec, machine_id=None)
    gpus = (spec.get("resources") or {}).get("gpus")
    if isinstance(gpus, dict) and gpus.get("indices") is not None:
        spec["resources"] = dict(spec["resources"], gpus=dict(gpus, indices=None, count=len(gpus["indices"])))
    return spec


def unpin_node(db: DbSession, node_id: int, why: str) -> list[str]:
    """1.7.3 (#533): a machine is removed, so nothing may stay pinned to it (its edit page could not be saved):
    each workload pinned there is placed automatically from now on, with its GPU choice dropped."""
    names = []
    for w in db.scalars(select(Workload).order_by(Workload.id)).all():
        if (w.spec or {}).get("machine_id") != node_id:
            continue
        w.spec = unpin_spec(w.spec)
        d = db.scalar(select(Deployment).where(Deployment.workload_id == w.id))
        if d is not None:
            d.gpu_keys = []
        w.updated_at = utcnow()
        event(db, w, "unpinned", f"{why}: placed automatically from now on.")
        names.append(w.name)
    db.flush()
    return names


# 1.3.1: a replica placed on a connected machine whose agent has not reported it for this long is shown
# as not picked up. An agent gets its work list within a second of a placement (or of connecting) and
# answers every list with the state of each replica on it, so two minutes of silence is not a slow start.
NOT_PICKED_UP_AFTER = timedelta(minutes=2)


def _version(v: Optional[str]) -> tuple[int, ...]:
    m = re.match(r"\d+(?:\.\d+)*", (v or "").strip().lstrip("v"))
    return tuple(int(x) for x in m.group(0).split(".")) if m else ()


def not_picked_up(r: Replica, now: datetime, connected: Callable[[int], bool]) -> Optional[str]:
    """Why a replica placed on a machine has not started: its agent, connected, never said a word
    about it (an agent too old for this server, one that drops its work list, a stuck agent). None
    when the replica is not in that situation."""
    from forgeyard.machines.protocol import PROTOCOL_VERSION

    node = r.node
    if node is None or r.final or r.state != "pending" or r.started_at is not None or r.download is not None:
        return None
    if r.workload.desired_state != "running":
        return None
    if r.reason and not r.reason.startswith(f"waiting for {node.name} to come online"):  # (1.4.5: "… (pinned)")
        return None  # its agent (or the scheduler) said why
    if not connected(node.id):
        return None  # offline: the machine's own state says so
    since = as_utc(r.updated_at)
    if node.connected_at is not None and as_utc(node.connected_at) > since:
        since = as_utc(node.connected_at)
    waited = now - since
    if waited < NOT_PICKED_UP_AFTER:
        return None
    minutes = int(waited.total_seconds() // 60)
    text = (f"{node.name}'s agent ({node.agent_version or 'unknown version'}) has not taken this replica for "
            f"{minutes} minute{'s' if minutes != 1 else ''}")
    theirs = _version(node.agent_version)
    old_protocol = node.protocol is not None and node.protocol < PROTOCOL_VERSION
    if old_protocol or not theirs or theirs < _version(__version__):
        return text + f"; update the agent (the server is {__version__})"
    return text + f"; restart the agent on {node.name} and look at its log"


def summary(w: Workload) -> dict:
    """One status for the list: running / starting / degraded / succeeded / failed / stopped / asleep…"""
    reps = w.replicas
    states = [r.state for r in reps]
    health = (w.spec or {}).get("health")
    ready = sum(1 for r in reps if r.state == "healthy" or (r.state == "running" and not health))
    if w.desired_state != "running":
        # 1.5.0: asleep (stopped because nobody used it; Start wakes it). Anything else not running is stopped.
        status = "stopping" if "stopping" in states else ("asleep" if w.desired_state == "asleep" else "stopped")
    elif w.kind == "task":
        if reps and all(r.final for r in reps):
            status = "succeeded" if all(r.state == "exited" and r.exit_code == 0 for r in reps) else "failed"
        elif any(s in LIVE_STATES or s == "backoff" for s in states):
            status = "running"
        else:
            status = "pending"
    else:
        if reps and ready == len(reps):
            status = "running"
        elif any(r.final for r in reps):
            status = "failed"
        elif any(s in ("unhealthy", "backoff", "failed") for s in states):
            status = "degraded"
        elif any(s in LIVE_STATES for s in states):
            status = "starting"
        else:
            status = "pending"
    return {"status": status, "ready": ready, "replicas": len(reps)}
