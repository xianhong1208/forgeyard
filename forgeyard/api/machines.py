"""Machines: admins see every machine; operators the shared pool and their teams' machines, without addresses or
network settings (1.7.1, #465, forgeyard/machines/sight.py); admins put machines in teams. Admins admins add (join tokens), revoke and remove, and choose
which GPUs Forgeyard may assign on each machine and how it reaches the internet (`fetch_via`, 1.4).
Operators and admins remove models from a machine's model cache (1.4). Admins upload an image file to a
machine (1.4, forgeyard/machines/upload.py), copy an image from one machine to another (1.4.1,
forgeyard/machines/imagecopy.py), and remove an engine image a machine no longer uses (1.4.2,
forgeyard/machines/engineimages.py). Admins see the command that updates a machine's agent (1.4.2,
forgeyard/install/update.py); everyone sees whether it is behind the server."""

from __future__ import annotations

from typing import Optional
from urllib.parse import unquote

from fastapi import APIRouter, Depends, Request
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session as DbSession, selectinload

from forgeyard import __version__, audit, teams as tm
from forgeyard.api.deps import Caller, current, fail, public_base, require_admin, require_operator
from forgeyard.api.tls import agent_commands
from forgeyard.config import get_settings
from forgeyard.db import Accelerator, JoinToken, Node, TeamMember, as_utc, get_db, new_session, utcnow
from forgeyard.install import commands as install_commands, update as agent_update
from forgeyard.machines import cache, engineimages, imagecopy, sight, store, upload
from forgeyard.machines.hub import OTHER_SERVER, hub
from forgeyard.machines.protocol import CLOSE_REVOKED, FEATURE_IMAGE_REMOVE, FEATURE_TUNNEL, FETCH_VIA, REACH_VIA
from forgeyard.models import prefetch
from forgeyard.security import front as tls_front
from forgeyard.security import replica_tls
from forgeyard.workloads import images, placement, state as wstate

router = APIRouter(prefix="/api/machines", tags=["machines"])


def accelerator_out(a: Accelerator, node: Node, assigned: dict[str, str]) -> dict:
    return {
        "key": a.key, "vendor": a.vendor, "index": a.index, "model": a.model, "arch": a.arch, "uuid": a.uuid,
        "vram_total": a.vram_total, "vram_free": a.vram_free, "vram_used": a.vram_used,
        "unified_memory": a.unified_memory, "driver": a.driver, "utilization": a.utilization,
        "temperature": a.temperature, "detail": a.detail or {}, "updated_at": a.updated_at,
        "allowed": placement.is_allowed(node, a), "assigned_to": assigned.get(a.key),
    }


def _public_changes(n: Node) -> list[dict]:
    from forgeyard.machines import gpu_changes

    return [{**c, "removed": [{k: v for k, v in g.items() if k != "deployments"} for g in c.get("removed") or []
                              if isinstance(g, dict)]} for c in gpu_changes.changes(n)]


# 1.7.1 (#465): what only admins see of a machine: its addresses, host name, network settings and agent plumbing.
ADMIN_FIELDS = ("hostname", "ip", "runtime_info", "features", "replica_tls", "fetch_via", "reach_via", "tunnel")


def machine_out(n: Node, db: Optional[DbSession] = None, view: sight.Sight = sight.EVERYTHING,
                teams: Optional[list[dict]] = None) -> dict:
    out = _machine_out(n, db)
    if teams is not None:
        out["teams"] = teams
    if not view.details:
        out.update({k: None for k in ADMIN_FIELDS})
        # Deployment names stay (every signed-in person sees deployments); the cards' detail is the collector's.
        for a in out["accelerators"]:
            a["detail"] = {}
    return out


def _machine_out(n: Node, db: Optional[DbSession] = None) -> dict:
    assigned = placement.usage(db, n.id).gpu_keys if db is not None else {}
    return {
        "id": n.id, "name": n.name, "hostname": n.hostname, "status": n.status,
        "connected": hub.connected_anywhere(n), "simulated": n.simulated,
        # 1.8.0 (#546): several servers on one database: its agent is connected to another one (the facts line says so).
        "on_other_server": hub.held_elsewhere(n),
        "agent_version": n.agent_version, "protocol": n.protocol, "labels": n.labels or {},
        "runtimes": n.runtimes or [], "platform": n.platform or {}, "collectors": n.collectors or {},
        "ip": n.ip, "joined_at": n.joined_at, "connected_at": n.connected_at,
        "last_heartbeat_at": n.last_heartbeat_at, "revoked_at": n.revoked_at, "revoked_by": n.revoked_by,
        "gpu_allowlist": n.gpu_allowlist, "features": n.features or [],
        # How the agent runs (1.4.2) stays out of the listing: admins get it as the update command.
        # Nor does its kept image listing (1.4.3): the engine pages and the machine's engine images show it.
        # 1.5.4: nor the GPUs last trusted (internal); its GPU changes without the deployments a removed GPU held
        # (Setup health names those for admins).
        "runtime_info": {**{k: v for k, v in (n.runtime_info or {}).items() if k not in ("install", "images", "gpu_set")},
                         **({"gpu_changes": _public_changes(n)} if "gpu_changes" in (n.runtime_info or {}) else {})},
        # 1.4.2 (#122): why the agent should be updated (older, older protocol, a feature missing), or null.
        "agent_behind": agent_update.behind(n), "server_version": __version__,
        # 1.4.5 (#163): how the gateway reaches its replicas: plain (an older agent) or TLS, and its certificate.
        "replica_tls": replica_tls.status(n),
        "fetch_via": n.fetch_via or "auto",
        # 1.7.0 (#194): how the gateway reaches its replicas (auto / tunnel / direct), and whether its agent can tunnel.
        "reach_via": n.reach_via or "auto", "tunnel": FEATURE_TUNNEL in (n.features or []),
        # 1.4: the largest image file an admin may upload to a machine (IMAGE_UPLOAD_MAX_GB).
        "image_upload_max_bytes": get_settings().image_upload_max_gb * upload.UNIT,
        # The per-model listing (1.4) is served by /api/machines/{id}/cache, not with every machine.
        "model_cache": {k: v for k, v in (n.model_cache or {}).items() if k not in ("models", "engines_detail")},
        "accelerators": [accelerator_out(a, n, assigned) for a in n.accelerators],
    }


def token_out(t: JoinToken) -> dict:
    return {"id": t.public_id, "created_at": t.created_at, "expires_at": t.expires_at, "created_by": t.created_by}


def _get(db: DbSession, machine_id: int, caller: Optional[Caller] = None) -> Node:
    """The machine; with `caller`, only one they see (1.7.1, #465): another answers as a missing one."""
    node = db.get(Node, machine_id)
    if node is None or (caller is not None and not sight.of(db, caller.user).sees(node.id)):
        raise fail(404, "not_found", "No such machine.")
    return node


def _teams_shown(db: DbSession, caller: Caller, ids: list[int]) -> dict[int, list[dict]]:
    """The teams of each machine: every one for admins, the caller's own for others (a team is not named to someone
    outside it)."""
    found = sight.teams_of(db, ids)
    if caller.user.role == "admin":
        return found
    mine = set(db.scalars(select(TeamMember.team_id).where(TeamMember.user_id == caller.user.id)).all())
    return {i: [t for t in ts if t["id"] in mine] for i, ts in found.items()}


@router.get("")
def list_machines(caller: Caller = Depends(current), db: DbSession = Depends(get_db)):
    settings = get_settings()
    view = sight.of(db, caller.user)
    nodes = [n for n in db.scalars(select(Node).options(selectinload(Node.accelerators)).order_by(Node.name)).all()
             if view.sees(n.id)]
    teams = _teams_shown(db, caller, [n.id for n in nodes])
    return {
        "machines": [machine_out(n, db, view, teams[n.id]) for n in nodes],
        "server_time": utcnow(),
        "heartbeat_interval": settings.heartbeat_seconds,
        "offline_after": settings.agent_offline_seconds,
        "can_manage": caller.user.role == "admin",
    }


class TeamsIn(BaseModel):
    teams: list[str] = Field(max_length=256)


@router.put("/{machine_id}/teams")
def set_machine_teams(machine_id: int, body: TeamsIn, caller: Caller = Depends(require_admin),
                      db: DbSession = Depends(get_db)):
    """1.7.1 (#465, admins only): the teams this machine belongs to, by name ([]: none, the shared pool). Its teams'
    operators see it and deploy on it, and their deployments place only on their team's machines. Nothing that runs
    moves now; a restart or a move places by the new rule. Audited as `machine.teams_changed`."""
    node = _get(db, machine_id)
    found = {}
    for name in dict.fromkeys(n.strip().lower() for n in body.teams):
        team = tm.by_name(db, name)
        if team is None:
            raise fail(404, "team_not_found", f"No team named {name}.")
        found[team.id] = team.name
    before = [t["name"] for t in sight.teams_of(db, [node.id])[node.id]]
    added, removed = sight.set_teams(db, node, set(found), caller.user.username)
    if added or removed:
        db.flush()
        after = [t["name"] for t in sight.teams_of(db, [node.id])[node.id]]
        audit.record(db, "machine.teams_changed", actor=caller.user, target=node.name, ip=caller.ip,
                     machine_id=node.id, before=before, after=after)
        db.commit()
    db.expire_all()
    node = db.scalar(select(Node).where(Node.id == machine_id).options(selectinload(Node.accelerators)))
    return {"machine": machine_out(node, db, teams=sight.teams_of(db, [node.id])[node.id])}


@router.post("/join-tokens", status_code=201)
def create_join_token(request: Request, caller: Caller = Depends(require_admin), db: DbSession = Depends(get_db)):
    token, row = store.issue_join_token(db, caller.user.username)
    audit.record(db, "machine.join_token_created", actor=caller.user, ip=caller.ip, token=row.public_id)
    db.commit()
    server = public_base(request)
    # Every way to add the machine pins the CA by its fingerprint: the agent trusts that CA only. Not when another
    # certificate serves the address (1.7.0, #441: a proxy such as Cloudflare in front): `proxy_certificate` says so.
    fingerprint, front = tls_front.pin(server)
    return {
        **token_out(row),
        "token": token,
        "server_url": server,
        **agent_commands(server, token),
        **install_commands.all_commands(server, token, fingerprint),
        "ca_fingerprint": fingerprint,
        "proxy_certificate": front.out() if front else None,
        "valid_minutes": int(store.JOIN_TOKEN_TTL.total_seconds() // 60),
    }


@router.get("/join-tokens")
def list_join_tokens(_: Caller = Depends(require_admin), db: DbSession = Depends(get_db)):
    return {"tokens": [token_out(t) for t in store.live_join_tokens(db)]}


@router.get("/join-tokens/{public_id}")
def join_token_status(public_id: str, _: Caller = Depends(require_admin), db: DbSession = Depends(get_db)):
    """One join token's state, for Add a machine's live step (#685): `unused` (still works), `used` (with the machine
    it admitted), `cancelled` or `expired`. Never the token or its hash."""
    row = db.scalar(select(JoinToken).where(JoinToken.public_id == public_id))
    if row is None:
        raise fail(404, "not_found", "No such join token.")
    machine = None
    if row.used_at is not None:
        # A cancelled token is marked used without a machine (cancel_join_token).
        state = "used" if row.node_id is not None else "cancelled"
        node = db.get(Node, row.node_id) if row.node_id is not None else None
        if node is not None:
            machine = {"id": node.id, "name": node.name}
    else:
        state = "unused" if utcnow() < as_utc(row.expires_at) else "expired"
    return {**token_out(row), "state": state, "used_at": row.used_at, "machine": machine}


@router.delete("/join-tokens/{public_id}")
def cancel_join_token(public_id: str, caller: Caller = Depends(require_admin), db: DbSession = Depends(get_db)):
    row = db.scalar(select(JoinToken).where(JoinToken.public_id == public_id, JoinToken.used_at.is_(None)))
    if row is None:
        raise fail(404, "not_found", "No such unused join token.")
    row.used_at = utcnow()
    audit.record(db, "machine.join_token_cancelled", actor=caller.user, ip=caller.ip, token=public_id)
    db.commit()
    return {"ok": True}


@router.post("/{machine_id}/revoke")
def revoke_machine(machine_id: int, caller: Caller = Depends(require_admin), db: DbSession = Depends(get_db)):
    node = _get(db, machine_id)
    if node.revoked_at is not None:
        raise fail(409, "already_revoked", "This machine is already revoked.")
    store.revoke(db, node, caller.user.username)
    wstate.unplace_node(db, node.id, f"{node.name} was revoked")
    prefetch.fail_all(db, node.id, f"{node.name} was revoked")
    audit.record(db, "machine.revoked", actor=caller.user, target=node.name, ip=caller.ip, machine_id=node.id)
    db.commit()
    closed = hub.close(node.id, CLOSE_REVOKED, "revoked by an admin")
    placement.place_and_poke(db)
    return {"machine": machine_out(node, db), "connection_closed": closed}


@router.delete("/{machine_id}")
def remove_machine(machine_id: int, caller: Caller = Depends(require_admin), db: DbSession = Depends(get_db)):
    node = _get(db, machine_id)
    name, was_revoked = node.name, node.revoked_at is not None
    wstate.unplace_node(db, node.id, f"{name} was removed")
    unpinned = wstate.unpin_node(db, node.id, f"{name}, the machine it was pinned to, was removed")
    db.delete(node)
    audit.record(db, "machine.removed", actor=caller.user, target=name, ip=caller.ip, machine_id=machine_id,
                 was_revoked=was_revoked, unpinned=unpinned or None)
    db.commit()
    closed = hub.close(machine_id, CLOSE_REVOKED, "removed by an admin")
    placement.place_and_poke(db)
    return {"ok": True, "connection_closed": closed, "unpinned": unpinned}


@router.get("/{machine_id}/agent-update")
def agent_update_command(machine_id: int, request: Request, _: Caller = Depends(require_admin),
                         db: DbSession = Depends(get_db)):
    """1.4.2 (#121): the complete command that brings this machine's agent to the server's version, built from
    how the agent said it runs (admins only: it names the machine's mounts, devices and settings)."""
    node = _get(db, machine_id)
    server = public_base(request)
    fingerprint, _ = tls_front.pin(server)
    return agent_update.plan(node, server=server, fingerprint=fingerprint, image=install_commands.agent_image())


class AllowlistIn(BaseModel):
    # None: every GPU of the machine. A list (possibly empty): only these accelerator keys.
    keys: Optional[list[str]] = Field(default=None, max_length=256)


@router.put("/{machine_id}/gpu-allowlist")
def set_gpu_allowlist(machine_id: int, body: AllowlistIn, caller: Caller = Depends(require_admin),
                      db: DbSession = Depends(get_db)):
    """Choose which GPUs Forgeyard may assign here. Refused while a workload uses a card that
    would be taken off the list: stop it first, so nothing keeps running outside the allowlist."""
    node = db.scalar(select(Node).where(Node.id == machine_id).options(selectinload(Node.accelerators)))
    if node is None:
        raise fail(404, "not_found", "No such machine.")
    gpus = {a.key: a for a in node.accelerators if placement.is_gpu(a)}
    if body.keys is not None:
        unknown = [k for k in body.keys if k not in gpus]
        if unknown:
            raise fail(422, "unknown_gpu", f"{node.name} has no GPU {unknown[0]!r}.")
        new = sorted(set(body.keys), key=lambda k: (gpus[k].vendor, gpus[k].index))
    else:
        new = None
    in_use = placement.usage(db, node.id).gpu_keys
    blocked = sorted({f"#{gpus[k].index} ({w})" for k, w in in_use.items()
                      if k in gpus and new is not None and k not in new})
    if blocked:
        raise fail(409, "gpu_in_use", f"Cannot take {', '.join(blocked)} off the list while it is in use. "
                                      "Stop that workload first.")

    def described(keys):
        if keys is None:
            return "all"
        return [f"#{gpus[k].index}" if k in gpus else k for k in keys]

    before = node.gpu_allowlist
    node.gpu_allowlist = new
    audit.record(db, "machine.gpu_allowlist_changed", actor=caller.user, target=node.name, ip=caller.ip,
                 machine_id=node.id, before=described(before), after=described(new),
                 keys=new if new is not None else "all")
    db.commit()
    placement.place_and_poke(db)
    db.expire_all()
    node = db.scalar(select(Node).where(Node.id == machine_id).options(selectinload(Node.accelerators)))
    return {"machine": machine_out(node, db)}


FETCH_VIA_TEXT = {"auto": "Auto (directly, through the server after a network failure)",
                  "server": "Always through the server", "direct": "Direct only"}


class FetchViaIn(BaseModel):
    fetch_via: str = Field(max_length=16)


@router.put("/{machine_id}/fetch-via")
def set_fetch_via(machine_id: int, body: FetchViaIn, caller: Caller = Depends(require_admin),
                  db: DbSession = Depends(get_db)):
    """How this machine fetches models and engine archives (1.4, D3/D9: admins only): "auto" (directly, and
    through the server after a network failure), "server" (always through the server) or "direct" (never
    through it). Its agent gets the new way with its next desired state, sent now; placement no longer
    avoids a machine that relays for a host it could not reach."""
    if body.fetch_via not in FETCH_VIA:
        raise fail(422, "bad_fetch_via", f"fetch_via is one of: {', '.join(FETCH_VIA)}.")
    node = _get(db, machine_id)
    before = node.fetch_via or "auto"
    if before != body.fetch_via:
        node.fetch_via = body.fetch_via
        audit.record(db, "node.fetch_via_changed", actor=caller.user, target=node.name, ip=caller.ip,
                     machine_id=node.id, before=before, after=body.fetch_via)
        db.commit()
        hub.poke(node.id)  # its replicas' and downloads' blocks say how to fetch them
        placement.place_and_poke(db)  # a replica waiting for a machine that can fetch it may now go here
    db.expire_all()
    node = db.scalar(select(Node).where(Node.id == machine_id).options(selectinload(Node.accelerators)))
    return {"machine": machine_out(node, db)}


class ReachViaIn(BaseModel):
    reach_via: str = Field(max_length=16)


@router.put("/{machine_id}/reach-via")
def set_reach_via(machine_id: int, body: ReachViaIn, caller: Caller = Depends(require_admin),
                  db: DbSession = Depends(get_db)):
    """How the gateway reaches this machine's replicas (1.7.0, #194; admins only): "auto" (directly, through the
    agent's tunnel while the server does not or cannot connect to a replica's port), "tunnel" (always through it) or
    "direct" (never). The gateway reads it with every request: nothing is sent to the agent."""
    if body.reach_via not in REACH_VIA:
        raise fail(422, "bad_reach_via", f"reach_via is one of: {', '.join(REACH_VIA)}.")
    node = _get(db, machine_id)
    before = node.reach_via or "auto"
    if before != body.reach_via:
        node.reach_via = body.reach_via
        audit.record(db, "node.reach_via_changed", actor=caller.user, target=node.name, ip=caller.ip,
                     machine_id=node.id, before=before, after=body.reach_via)
        db.commit()
    db.expire_all()
    node = db.scalar(select(Node).where(Node.id == machine_id).options(selectinload(Node.accelerators)))
    return {"machine": machine_out(node, db)}


# ---------------------------------------------------------------------------- the model cache (1.4)
@router.get("/{machine_id}/cache")
def machine_cache(machine_id: int, caller: Caller = Depends(current), db: DbSession = Depends(get_db)):
    """The models in this machine's model cache, with their sizes, the catalog models they are, and
    the deployments there that use them (as its agent last reported)."""
    return cache.view(db, _get(db, machine_id, caller), caller.user)


class CacheRemoveIn(BaseModel):
    key: str = Field(min_length=1, max_length=800)


@router.post("/{machine_id}/cache/remove")
def remove_from_cache(machine_id: int, body: CacheRemoveIn, caller: Caller = Depends(require_operator),
                      db: DbSession = Depends(get_db)):
    """Delete one model (or engine) from this machine's cache. Refused while a deployment there uses
    it: stop that first. Its agent checks again before it deletes anything."""
    node = _get(db, machine_id, caller)
    found = cache.find(node.model_cache or {}, body.key)
    if found is None:
        raise fail(404, "not_in_cache", f"{node.name} does not report that model in its cache (any more).")
    users = cache.users_of(db, node.id, found.target)
    if users:
        names = ", ".join(u["name"] for u in users)
        raise fail(409, "model_in_use", f"{found.title} is in use by {names} on {node.name}. Stop "
                                        f"{'it' if len(users) == 1 else 'them'} first.", in_use=users)
    answer = cache.ask(node, {"type": "cache_remove", "key": body.key})
    audit.record(db, "model.cache_removed", actor=caller.user, target=node.name, ip=caller.ip, machine_id=node.id,
                 key=body.key, model=found.title, freed_bytes=answer.get("freed_bytes") or 0)
    db.commit()
    db.expire_all()
    return {"ok": True, "freed_bytes": answer.get("freed_bytes") or 0, "cache": cache.view(db, _get(db, machine_id), caller.user)}


@router.post("/{machine_id}/cache/remove-partial")
def remove_partial_downloads(machine_id: int, caller: Caller = Depends(require_operator),
                             db: DbSession = Depends(get_db)):
    """Delete what unfinished downloads left in this machine's cache (refused by the agent while a
    download runs there)."""
    node = _get(db, machine_id, caller)
    answer = cache.ask(node, {"type": "cache_prune"})
    audit.record(db, "model.cache_removed", actor=caller.user, target=node.name, ip=caller.ip, machine_id=node.id,
                 key=None, model="partial downloads", freed_bytes=answer.get("freed_bytes") or 0)
    db.commit()
    db.expire_all()
    return {"ok": True, "freed_bytes": answer.get("freed_bytes") or 0, "cache": cache.view(db, _get(db, machine_id), caller.user)}


# ---------------------------------------------------------------------------- uploading an image file (1.4)
def _upload_caller(request: Request, machine_id: int) -> tuple[Caller, Node]:
    """In a thread, with a session of its own (an upload lasts minutes; no database connection is held)."""
    db = new_session()
    try:
        caller = require_admin(current(request, db))
        node = _get(db, machine_id)
        _ = (caller.user.id, caller.user.username, node.id, node.name)  # loaded before the session closes
        return caller, node
    finally:
        db.close()


def _upload_audit(caller: Caller, node: Node, **detail) -> None:
    db = new_session()
    try:
        audit.record(db, "node.image_uploaded", actor=caller.user, target=node.name, ip=caller.ip, machine_id=node.id,
                     **detail)
        db.commit()
    finally:
        db.close()


def _matches(items: list[dict]) -> list[dict]:
    db = new_session()
    try:
        return [{**i, "matches": upload.recipe_matches(db, i)} for i in items]
    finally:
        db.close()


@router.post("/{machine_id}/images")
async def upload_image(machine_id: int, request: Request):
    """Upload an image file (`docker save`, optionally gzip) to this machine (1.4, admins only): streamed through
    the server to its agent, which loads it into its container engine. The body is the file; Content-Length is
    required; `X-Filename` names it in the audit log. Answers what was loaded, and which recipe image each one
    is (checked by its recorded ids, or named by a tag-only recipe image)."""
    caller, node = await run_in_threadpool(_upload_caller, request, machine_id)
    limit = get_settings().image_upload_max_gb * upload.UNIT
    length = request.headers.get("content-length") or ""
    if not length.isdigit():
        raise fail(411, "length_required", "The upload must say its size (Content-Length).")
    size = int(length)
    if size <= 0:
        raise fail(400, "upload_empty", "The file is empty.")
    if size > limit:
        raise fail(413, "upload_too_large", f"The file is {size / upload.UNIT:.1f} GiB; the limit is "
                                            f"{get_settings().image_upload_max_gb} GiB (IMAGE_UPLOAD_MAX_GB).")
    name = unquote(request.headers.get("x-filename") or "")[:200] or "image.tar"
    try:
        upload.precheck(node)  # refused before a byte moves: not an upload, not audited
    except upload.UploadFailed as e:
        raise fail(e.status, e.code, e.message) from None
    try:
        answer = await upload.receive(request, node, size, name)
    except upload.UploadFailed as e:
        await run_in_threadpool(_upload_audit, caller, node, file=name, bytes=size, ok=False, reason=e.message[:200])
        raise fail(e.status, e.code, e.message) from None
    if not answer.get("ok"):
        reason = str(answer.get("reason") or "the agent could not load it")[:400]
        await run_in_threadpool(_upload_audit, caller, node, file=name, bytes=size, ok=False, reason=reason[:200])
        raise fail(422, "image_load_failed", f"{node.name}: {reason}")
    items = await run_in_threadpool(_matches, list(answer.get("images") or []))
    await run_in_threadpool(_upload_audit, caller, node, file=name, bytes=size, ok=True,
                            images=[{"id": i.get("id"), "tags": i.get("tags")} for i in items][:8])
    return {"ok": True, "bytes": size, "images": items}


# ---------------------------------------------------------------------------- copying an image (1.4.1, #104)
def _copy_callers(request: Request, target_id: int, source_id: int) -> tuple[Caller, Node, Node]:
    db = new_session()
    try:
        caller = require_admin(current(request, db))
        target, source = _get(db, target_id), _get(db, source_id)
        _ = (caller.user.id, caller.user.username, target.id, target.name, source.id, source.name)
        return caller, target, source
    finally:
        db.close()


def _copy_audit(caller: Caller, target: Node, source: Node, **detail) -> None:
    db = new_session()
    try:
        audit.record(db, "node.image_copied", actor=caller.user, target=target.name, ip=caller.ip,
                     machine_id=target.id, from_machine=source.name, from_machine_id=source.id, **detail)
        db.commit()
    finally:
        db.close()


@router.get("/{machine_id}/images")
async def machine_images(machine_id: int, request: Request):
    """The images in this machine's container engine (1.4.1, admins only), as its agent lists them, each with the
    recipe image it is (by its recorded ids, or named by a tag-only recipe image): what can be copied from it."""
    caller, node, _ = await run_in_threadpool(_copy_callers, request, machine_id, machine_id)
    try:
        items = await imagecopy.list_images(node)
    except imagecopy.CopyFailed as e:
        raise fail(e.status, e.code, e.message) from None
    return {"machine_id": node.id, "images": await run_in_threadpool(_matches, items[:256])}


class ImageCopyIn(BaseModel):
    source_id: int
    image: str = Field(min_length=1, max_length=80)


@router.post("/{machine_id}/images/copy")
async def copy_image(machine_id: int, body: ImageCopyIn, request: Request):
    """Copy an image from another machine to this one (1.4.1, admins only): the source's agent saves it, the server
    passes it on storing nothing, this machine's agent loads it. Answers what was loaded, which recipe image each
    one is, and whether it is the image the source has (its content id). Audited as `node.image_copied`."""
    caller, target, source = await run_in_threadpool(_copy_callers, request, machine_id, body.source_id)
    limit = get_settings().image_upload_max_gb * upload.UNIT
    try:
        answer = await imagecopy.copy(source, target, body.image, limit)
    except (imagecopy.CopyFailed, upload.UploadFailed) as e:
        if e.code not in ("bad_image", "same_machine", "source_offline", "source_cannot_save", "source_busy",
                          "machine_offline", "agent_cannot_load", "upload_busy"):  # refused before a byte moved
            await run_in_threadpool(_copy_audit, caller, target, source, image=body.image[:80], ok=False,
                                    reason=e.message[:200])
        raise fail(e.status, e.code, e.message) from None
    sent = answer.get("bytes") or 0
    if not answer.get("ok"):
        reason = str(answer.get("reason") or "the agent could not load it")[:400]
        await run_in_threadpool(_copy_audit, caller, target, source, image=body.image[:80], bytes=sent, ok=False,
                                reason=reason[:200])
        raise fail(422, "image_load_failed", f"{target.name}: {reason}")
    saved = answer.get("saved")
    items = await run_in_threadpool(_matches, list(answer.get("images") or []))
    items = [{**i, "same_as_source": imagecopy.same_image(saved, i)} for i in items]
    await run_in_threadpool(_copy_audit, caller, target, source, image=body.image[:80], bytes=sent, ok=True,
                            images=[{"id": i.get("id"), "tags": i.get("tags"), "content": i.get("content")}
                                    for i in items][:8])
    return {"ok": True, "bytes": sent, "images": items, "source": {"id": source.id, "name": source.name},
            "saved": saved}


# ---------------------------------------------------------------------------- engine images (1.4.2, #123)
def _signed_in(request: Request, machine_id: int) -> tuple[Caller, Node]:
    db = new_session()
    try:
        caller = current(request, db)
        node = _get(db, machine_id, caller)
        _ = (caller.user.id, caller.user.username, caller.user.role, node.id, node.name, node.features)
        return caller, node
    finally:
        db.close()


def _engine_view(node: Node, user, answer: dict) -> dict:
    db = new_session()
    try:
        return engineimages.view(db, node, user, answer)
    finally:
        db.close()


@router.get("/{machine_id}/engine-images")
async def machine_engine_images(machine_id: int, request: Request):
    """The engine images on this machine that a recipe names (everyone signed in), as its agent lists them now: each
    with its size, the recipes that name it, the deployments there that use it, and whether an admin may remove it.
    The machine's other images are only counted."""
    caller, node = await run_in_threadpool(_signed_in, request, machine_id)
    note = engineimages.listing_note(node)
    if note is not None:
        return engineimages.unlisted(node, caller.user, note)
    try:
        answer = await imagecopy.list_answer(node)
    except imagecopy.CopyFailed as e:
        return engineimages.unlisted(node, caller.user, e.message)
    return await run_in_threadpool(_engine_view, node, caller.user, answer)


class EngineImageRemoveIn(BaseModel):
    image: str = Field(min_length=1, max_length=80)


def _remove_check(node: Node, wanted: str, answer: dict) -> list[dict]:
    db = new_session()
    try:
        item = next((i for i in answer.get("images") or [] if i.get("id") == wanted), None)
        matches, _ = engineimages.precheck(db, node, item, answer)
        return matches
    finally:
        db.close()


def _remove_audit(caller: Caller, node: Node, **detail) -> None:
    db = new_session()
    try:
        audit.record(db, "node.image_removed", actor=caller.user, target=node.name, ip=caller.ip, machine_id=node.id,
                     **detail)
        db.commit()
    finally:
        db.close()


@router.post("/{machine_id}/engine-images/remove")
async def remove_engine_image(machine_id: int, body: EngineImageRemoveIn, request: Request):
    """Remove an engine image from this machine (admins only), named by its id as the machine lists it. Refused for
    an image no recipe names (not Forgeyard's), the agent's own image, and one a replica there uses; the agent checks
    again and never forces it. Audited as `node.image_removed`."""
    caller, node = await run_in_threadpool(_upload_caller, request, machine_id)
    wanted = images.normalize(body.image)
    if wanted is None:
        raise fail(422, "bad_image", "Name the image by its id (sha256:…), as the machine lists it.")
    conn = hub.reach(node)   # 1.8.1 (#571): a Remote when another server holds the stream
    if conn is None and hub.held_elsewhere(node):   # 1.8.0 (#196)
        raise fail(409, OTHER_SERVER, hub.other_server_text(node.name))
    if conn is None:
        raise fail(409, "machine_offline", f"{node.name}'s agent is not connected. Try again once it is online.")
    if FEATURE_IMAGE_REMOVE not in conn.features:
        raise fail(409, "agent_too_old", f"{node.name}'s agent is too old to remove engine images. Update the agent.")
    try:
        answer = await imagecopy.list_answer(node)  # the agent's listing now: only an id of it is ever sent
    except imagecopy.CopyFailed as e:
        raise fail(e.status, e.code, e.message) from None
    matches = await run_in_threadpool(_remove_check, node, wanted, answer)
    said = await engineimages.ask_remove(node, wanted)
    item = said.get("image") or next(i for i in answer["images"] if i.get("id") == wanted)
    detail = {"image": wanted, "tags": list(item.get("tags") or [])[:8],
              "recipes": sorted({m["recipe"] for m in matches})[:8]}
    if not said.get("ok"):
        await run_in_threadpool(_remove_audit, caller, node, ok=False, code=said.get("code"),
                                reason=str(said.get("reason") or "")[:200], **detail)
        raise engineimages.refused(node, said)
    await run_in_threadpool(_remove_audit, caller, node, ok=True, freed_bytes=said.get("freed_bytes") or 0, **detail)
    return {"ok": True, "image": item, "freed_bytes": said.get("freed_bytes") or 0, "free_bytes": said.get("free_bytes"),
            "total_bytes": said.get("total_bytes")}
