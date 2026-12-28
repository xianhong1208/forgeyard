"""Endpoints the agent talks to: POST /agent/v1/join and the WebSocket /agent/v1/stream.

They live outside /api on purpose. They never read the browser's session cookie (an agent
authenticates with its join token, then with a signed challenge (1.7.1, #466: machines/agentkey.py) or, before
1.7.1, with its machine credential as a Bearer token), so
the console's CSRF rules have nothing to protect here, while the host check (421) still
applies to every request and to the WebSocket handshake (see security/middleware.py).
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
from typing import Optional

import anyio
from fastapi import APIRouter, Depends, Request, WebSocket
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field, ValidationError
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session as DbSession
from sqlalchemy.orm.exc import StaleDataError
from starlette.websockets import WebSocketDisconnect

from forgeyard import __version__, audit
from forgeyard.api.deps import fail
from forgeyard.config import get_settings
from forgeyard.db import Node, get_db, new_session
from forgeyard.gateway import waking
from forgeyard.machines import agentkey, store
from forgeyard.machines.hub import Connection, hub
from forgeyard.machines.messages import (CacheRemovedIn, CertRequestIn, GpuCheckIn, HeartbeatIn, HelloIn, ImageListedIn, ImageLoadedIn,
                                         ImageRemovedIn, ImageSavedIn, InventoryMsgIn, LogsIn, RelaySentIn, StatusIn,
                                         same_end)
from forgeyard.machines.protocol import (
    AGENT_MESSAGES,
    CHALLENGE_PATH,
    CLOSE_BAD_MESSAGE,
    CLOSE_PROTOCOL,
    CLOSE_REPLACED,
    CLOSE_REVOKED,
    FEATURE_GUARD_TLS,
    FEATURE_WORKLOADS,
    JOIN_PATH,
    MAX_MESSAGE_BYTES,
    PROTOCOL_VERSION,
    SERVER_FEATURES,
    STREAM_PATH,
)
from forgeyard.workloads import placement, state as wstate
from forgeyard.security import replica_tls
from forgeyard.security.client import client_ip
from forgeyard.security.ratelimit import limiter, retry_after

router = APIRouter(tags=["agent"])
log = logging.getLogger("forgeyard.machines")

HELLO_TIMEOUT = 15.0


class JoinIn(BaseModel):
    join_token: str = Field(max_length=200)
    protocol: int
    name: Optional[str] = Field(default=None, max_length=255)
    hostname: Optional[str] = Field(default=None, max_length=255)
    agent_version: Optional[str] = Field(default=None, max_length=64)
    # 1.7.1 (#466): the machine's Ed25519 public key; the machine then gets no bearer credential.
    public_key: Optional[str] = Field(default=None, max_length=64)


@router.post(JOIN_PATH)
def join(body: JoinIn, request: Request, db: DbSession = Depends(get_db)):
    """Trade a one-time join token for this machine's identity: its public key is stored (1.7.1), or, for an agent
    that sends none, a bearer credential is made (shown once, stored hashed)."""
    settings = get_settings()
    ip = client_ip(request)
    attempt = limiter.begin_attempt("join", ip, settings.login_free_failures, settings.login_ip_failures)
    if attempt.wait:
        raise fail(429, "rate_limited", "Too many tries. Wait a moment.", retry_after=retry_after(attempt.wait))
    if body.protocol != PROTOCOL_VERSION:
        attempt.not_counted()
        # Checked before the token is spent, so an old agent does not burn it.
        raise fail(400, "protocol_unsupported",
                   f"This server speaks agent protocol {PROTOCOL_VERSION}; the agent speaks {body.protocol}. "
                   "Use the agent from the same Forgeyard version.", server_protocol=PROTOCOL_VERSION)
    # 1.7.1 (#466): the key is checked before the token is spent too.
    public_key = None
    if body.public_key is not None:
        public_key = agentkey.valid_public_key(body.public_key)
        if public_key is None:
            attempt.not_counted()
            raise fail(400, "public_key_invalid", "The agent sent a public key that is not an Ed25519 key.")
        if db.scalar(select(Node.id).where(Node.public_key == public_key)) is not None:
            attempt.not_counted()
            raise fail(409, "public_key_in_use", "Another machine holds this key. Join again with --rejoin.")
    elif settings.agent_key_required:
        attempt.not_counted()
        raise fail(400, "agent_key_required",
                   "This server accepts only agents that hold a key pair (AGENT_KEY_REQUIRED). Use the agent of the "
                   "server's version.")
    token = store.redeem_join_token(db, body.join_token)
    if token is None:  # the try stays counted
        audit.record(db, "machine.join_refused", ip=ip, hostname=(body.hostname or "")[:64] or None)
        db.commit()
        raise fail(403, "join_token_invalid",
                   "That join token is unknown, used or expired. Create a new one on the Machines page.")
    attempt.not_counted()  # a right token does not clear this address's earlier wrong ones
    credential, node = store.create_node(db, name=body.name, hostname=body.hostname,
                                         agent_version=body.agent_version, protocol=body.protocol, ip=ip,
                                         public_key=public_key)
    token.node_id = node.id
    audit.record(db, "machine.joined", actor_name=token.created_by, target=node.name, ip=ip,
                 machine_id=node.id, hostname=node.hostname, token=token.public_id,
                 identity="key" if public_key else "bearer")
    db.commit()
    log.info("Machine %r joined from %s.", node.name, ip)
    return {
        "node_id": node.id,
        "name": node.name,
        "credential": credential,   # None for a machine that sent its public key
        "protocol": PROTOCOL_VERSION,
        "heartbeat_interval": settings.heartbeat_seconds,
        "offline_after": settings.agent_offline_seconds,
    }


@router.post(CHALLENGE_PATH)
def challenge():
    """1.7.1 (#466): a one-time nonce for an agent to sign (machines/agentkey.py). It names no machine and says
    nothing about any: the signature is checked when the stream opens."""
    nonce, issued_at = agentkey.challenges.issue()
    return {"nonce": nonce, "issued_at": issued_at, "expires_in": int(agentkey.CHALLENGE_TTL)}


# ---------------------------------------------------------------------------- stream
async def deny(ws: WebSocket, status: int, code: str, message: str) -> None:
    """Refuse a WebSocket handshake with an HTTP status the agent can act on."""
    if "websocket.http.response" in ws.scope.get("extensions", {}):
        await ws.send_denial_response(JSONResponse({"detail": {"code": code, "message": message}}, status_code=status))
    else:  # servers without the denial-response extension: a plain refusal (HTTP 403)
        await ws.close(code=1008)


def _bearer(ws: WebSocket) -> Optional[str]:
    header = ws.headers.get("authorization", "")
    scheme, _, value = header.partition(" ")
    return value.strip() if scheme.lower() == "bearer" and value.strip() else None


def _db_call(fn, *args):
    db = new_session()
    try:
        result = fn(db, *args)
        db.commit()
        return result
    finally:
        db.close()


def _auth(db: DbSession, credential: Optional[str]) -> Optional[int]:
    """The tunnel's bearer: a session token (1.7.1) or the machine's bearer credential."""
    node = store.authenticate(db, credential)
    return node.id if node else None


def _stream_auth(db: DbSession, header: str, host: str) -> tuple[Optional[int], str, Optional[str], Optional[str]]:
    """(machine id or None, how, why not, reason): how is "key" for a signed challenge (1.7.1, #466), "bearer" for a
    machine credential; why not, for a refused signed challenge whose host does not match; reason, agentkey.check_proof's
    reason for a refused signed challenge. A session token never opens a stream."""
    fields = agentkey.parse_authorization(header)
    if fields is not None:
        node, reason = store.authenticate_key(db, fields, host)
        if reason == agentkey.HOST_MISMATCH:
            log.warning("Machine %s signed in with its key for another host. %s", fields["node"],
                        agentkey.host_mismatch_text(host, fields.get("host")))
        return (node.id if node else None), "key", (agentkey.host_mismatch_text(host, fields.get("host"))
                                                     if reason == agentkey.HOST_MISMATCH else None), reason
    scheme, _, value = header.partition(" ")
    if scheme.lower() != "bearer":
        return None, "bearer", None, None
    node = store.authenticate_bearer(db, value.strip())
    return (node.id if node else None), "bearer", None, None


def _live_node(db: DbSession, node_id: int) -> Optional[Node]:
    node = db.get(Node, node_id)
    return node if store.is_live(node) else None


def _hello(db: DbSession, node_id: int, hello: HelloIn, ip: str, how: str = "bearer", host: str = "") -> Optional[dict]:
    node = _live_node(db, node_id)
    if node is None:
        return None
    store.apply_hello(db, node, hello, ip)
    from forgeyard.models import prefetch

    prefetch.on_hello(db, node)
    out = {"node_id": node.id, "name": node.name}
    if hello.agent_key is not None:
        # 1.7.1 (#466): an agent that holds a key pair. On a connection its bearer credential opened, the key replaces
        # the credential here, in the hello's transaction, before the welcome names the binding below; only when its
        # signed challenge passes through this connection's path (store.register_key).
        if how == "bearer":
            reason = store.register_key(db, node, hello.agent_key, host, ip)
            if reason is None:
                out["agent_key"] = "registered"
            else:
                # Kept until the next hello (apply_hello replaces runtime_info): Setup health says why.
                out["agent_key"] = reason
                why = {"reason": reason}
                if reason == agentkey.HOST_MISMATCH:
                    why.update(received=agentkey.auth_host(host), dialled=agentkey.auth_host(hello.agent_key.host or ""))
                    out["agent_key_detail"] = agentkey.host_mismatch_text(host, hello.agent_key.host)
                node.runtime_info = {**(node.runtime_info or {}), "agent_key": why}
        elif node.public_key == hello.agent_key.public_key:
            out["agent_key"] = "registered"
    if FEATURE_GUARD_TLS in hello.features and FEATURE_WORKLOADS in hello.features:
        # 1.4.5 (#163): the name its guards' certificate must carry and the CA that signs it; the agent asks for a
        # certificate when it has none for both (security/replica_tls.py).
        try:
            replica_tls.ensure_ca()
            out["replica_tls"] = {"name": replica_tls.binding_name(node), "ca": replica_tls.ca_fingerprint()}
        except replica_tls.IssueError as e:
            log.error("Machine %r serves its replicas over TLS, but no certificate can be made for it: %s", node.name,
                      e.reason)
            replica_tls.record_error(node, e.reason)
    return out


def _issue(db: DbSession, node_id: int, csr: str) -> Optional[dict]:
    """1.4.5 ("guard_tls"): sign the machine's key guards' certificate. None: the machine was revoked."""
    node = _live_node(db, node_id)
    if node is None:
        return None
    try:
        chain, info = replica_tls.issue(node, csr)
    except replica_tls.IssueError as e:
        replica_tls.record_error(node, e.reason)
        log.warning("Refused a replica certificate for machine %r: %s", node.name, e.reason)
        return {"ok": False, "code": e.code, "reason": e.reason}
    replica_tls.record(node, info)
    log.info("Signed the replica certificate of machine %r (%s, serial %s, until %s).", node.name, info["name"],
             info["serial"][:16], info["not_after"][:10])
    return {"ok": True, "chain": chain, "name": info["name"], "not_after": info["not_after"], "ca": info["ca"]}


def _images_kept(db: DbSession, node_id: int, said) -> None:
    """1.4.3 (#140): keep the machine's image listing up to date for the engine pages: a listing replaces it, a
    removal the agent confirmed takes the image out, an upload it loaded adds the images."""
    from forgeyard.machines import engineimages

    node = _live_node(db, node_id)
    if node is None:
        return
    if isinstance(said, ImageListedIn):
        engineimages.remember(node, said.model_dump())
    elif isinstance(said, ImageRemovedIn):
        if said.image is not None:
            engineimages.forget(node, said.image.id)
    else:
        engineimages.add_loaded(node, [i.model_dump() for i in said.images])


def _heartbeat(db: DbSession, node_id: int, hb: HeartbeatIn, ip: str) -> bool:
    node = _live_node(db, node_id)
    if node is None:
        return False
    store.apply_heartbeat(db, node, hb.metrics, ip, hb.replicas)
    from forgeyard.training import system

    system.record(db, node)   # 1.8.1 (#603): the running training jobs' GPU samples, from the readings just applied
    return True


def _inventory(db: DbSession, node_id: int, msg: InventoryMsgIn, ip: str) -> bool:
    node = _live_node(db, node_id)
    if node is None:
        return False
    node.last_heartbeat_at = store.utcnow()
    node.status = "online"
    store.apply_inventory(db, node, msg.inventory)
    return True


def _gpu_check(db: DbSession, node_id: int, msg: GpuCheckIn) -> bool:
    """1.4.5 (#202): the agent's GPU access check changed; kept in runtime_info["gpu_check"] (None: nothing to check).
    When new processes can open the GPUs again, what was waiting for them is placed."""
    node = _live_node(db, node_id)
    if node is None:
        return False
    info = dict(node.runtime_info or {})
    was = (info.get("gpu_check") or {}).get("ok")
    if msg.gpu_check is None:
        info.pop("gpu_check", None)
    else:
        info["gpu_check"] = msg.gpu_check
    node.runtime_info = info
    now = (msg.gpu_check or {}).get("ok")
    if was is False and now is not False:
        log.info("New processes on machine %s can open its GPUs again.", node.name)
        db.commit()
        placement.place_and_poke(db)
    elif now is False and was is not False:
        log.warning("New processes on machine %s cannot open its GPUs: %s", node.name, msg.gpu_check.get("reason"))
    return True


def _desired(db: DbSession, node_id: int, revision: int) -> Optional[dict]:
    if _live_node(db, node_id) is None:
        return None
    return wstate.desired_message(db, node_id, revision)


def _status(db: DbSession, node_id: int, msg: StatusIn) -> Optional[bool]:
    """Apply a status message. None: the machine was revoked. True: its desired state changed."""
    node = _live_node(db, node_id)
    if node is None:
        return None
    try:
        changed = wstate.apply_status(db, node, msg)
        db.commit()
    except (StaleDataError, IntegrityError):
        # A replica it reports was deleted with its deployment after the report read it (the delete is another
        # request's commit). Applied again, the report reads what is left and skips what is gone; a second failure
        # is not that race and is refused as before.
        db.rollback()
        db.info.pop("ready_workloads", None)
        node = _live_node(db, node_id)
        if node is None:
            return None
        changed = wstate.apply_status(db, node, msg)
        db.commit()
    waking.changed(db.info.pop("ready_workloads", ()))  # 1.5.0: requests waiting for a wake look at once
    if changed:  # a replica finished (its resources are free for what is waiting) or moves elsewhere
        placement.place_and_poke(db)
        hub.poke(node_id)  # its agent drops a replica that was taken off this machine
    return changed


def _cache(db: DbSession, node_id: int, model_cache: dict) -> bool:
    """1.4: the model cache as it is after a removal, stored before the request that asked is answered."""
    node = _live_node(db, node_id)
    if node is None:
        return False
    from forgeyard.models import prefetch

    prefetch.store_cache(db, node, model_cache)
    return True


def _place(db: DbSession) -> None:
    placement.place_and_poke(db)


def _went_away(db: DbSession, node_id: int) -> None:
    node = db.get(Node, node_id)
    if node is not None and node.status == "online":
        node.status = "offline"


async def _error_close(ws: WebSocket, close_code: int, code: str, message: str) -> None:
    try:
        await ws.send_json({"v": PROTOCOL_VERSION, "type": "error", "code": code, "message": message})
        await ws.close(code=close_code, reason=code)
    except (WebSocketDisconnect, RuntimeError):
        pass


def _refused(node_id: int, kind, e: BaseException) -> None:
    """The server's own line for a message it refuses (the agent only hears the exception's type)."""
    log.warning("Refused a %r message from machine %s and closed its connection (bad_message): %s: %s",
                str(kind)[:40], node_id, type(e).__name__, str(e)[:300], exc_info=e)


def _parse(text: str, model):
    data = json.loads(text)
    if not isinstance(data, dict):
        raise ValueError("not an object")
    if data.get("v") != PROTOCOL_VERSION:
        raise _ProtocolMismatch(data.get("v"))
    return model.model_validate(data)


class _ProtocolMismatch(Exception):
    pass


@router.websocket(STREAM_PATH)
async def stream(ws: WebSocket):
    # A browser always sends Origin on a WebSocket; the agent never does. Refusing it means no
    # web page can ever drive this endpoint, whatever a browser would attach to the request.
    if ws.headers.get("origin"):
        await deny(ws, 403, "browser_refused", "This endpoint is for Forgeyard agents, not browsers.")
        return
    host = ws.headers.get("host", "")
    node_id, how, why, reason = await run_in_threadpool(_db_call, _stream_auth, ws.headers.get("authorization", ""),
                                                        host)
    if node_id is None:
        if why is not None:
            await deny(ws, 401, agentkey.HOST_MISMATCH, why)
        elif reason == agentkey.CHALLENGE_REFUSED:
            # 1.8.0 (#196): the nonce, not the machine: expired, used, or issued by a server with another secret key
            # (or before this server's start). An agent from 1.8.0 fetches a new one and tries again; an older one
            # stops, as it did on credential_refused.
            await deny(ws, 401, agentkey.CHALLENGE_REFUSED,
                       "The challenge was refused (expired, already used, or issued by a server with another secret "
                       "key): fetch a new one. Several servers must share one secret key and keep their clocks in step.")
        elif how == "bearer" and get_settings().agent_key_required:
            await deny(ws, 401, "bearer_refused",
                       "This server accepts only agents that hold a key pair (AGENT_KEY_REQUIRED). Update the agent "
                       "and join again with a new token.")
        else:
            await deny(ws, 401, "credential_refused",
                       "This machine credential is unknown or was revoked. Join again with a new token.")
        return
    ip = client_ip(ws)   # 1.6.5: through TRUSTED_PROXIES, as for join (the replica address check compares with it)
    await ws.accept()

    try:
        text = await asyncio.wait_for(ws.receive_text(), HELLO_TIMEOUT)
        hello = _parse(text, HelloIn)
    except _ProtocolMismatch as e:
        await _error_close(ws, CLOSE_PROTOCOL, "protocol_unsupported",
                           f"This server speaks agent protocol {PROTOCOL_VERSION}, the agent sent {e.args[0]}.")
        return
    except (asyncio.TimeoutError, ValueError, ValidationError, KeyError) as e:
        await _error_close(ws, CLOSE_BAD_MESSAGE, "bad_hello", f"The first message must be a valid hello ({type(e).__name__}).")
        return
    except WebSocketDisconnect:
        return

    connection = hello.runtime_info.pop("connection", None)
    if "address" in hello.runtime_info:
        # 1.4.5 (#171): whether the agent runs on this server's own host (see messages.same_end); kept with the
        # address its replicas are published on, for the setup advisor's loopback check.
        hello.runtime_info["same_host"] = same_end(connection, (ws.client.host, ws.client.port) if ws.client else None)
    features = set(hello.features) & set(SERVER_FEATURES)
    conn = Connection(node_id, features=features)
    replaced = hub.attach(conn)
    if replaced is not None:
        replaced.close(CLOSE_REPLACED, "another agent connected with this credential")
    try:
        welcome = await run_in_threadpool(_db_call, _hello, node_id, hello, ip, how, host)
        if welcome is None:
            await _error_close(ws, CLOSE_REVOKED, "revoked", "This machine was revoked.")
            return
        if hello.agent_key is not None:
            # 1.7.1 (#466): for its relay, upload and tunnel requests; renewed in _serve.
            token, ttl = agentkey.sessions.issue(node_id)
            welcome["session_token"] = {"token": token, "expires_in": ttl}
        settings = get_settings()
        await ws.send_json({"v": PROTOCOL_VERSION, "type": "welcome", **welcome, "server_version": __version__,
                            "heartbeat_interval": settings.heartbeat_seconds,
                            "offline_after": settings.agent_offline_seconds,
                            "features": sorted(SERVER_FEATURES)})
        if FEATURE_WORKLOADS in features:
            conn.dirty.set()  # the desired state goes out right after the welcome
            await run_in_threadpool(_db_call, _place)  # this machine may take what is waiting
        await _serve(ws, conn, node_id, ip, sessions=hello.agent_key is not None)
    except WebSocketDisconnect:
        pass
    finally:
        conn.fail_pending()
        from forgeyard.machines.tunnel import tunnels

        tunnels.stream_closed(conn)   # 1.8.1 (#572): a tunnel asked for on it will never come
        if hub.detach(conn):
            # Shielded: when the handler is cancelled (the server shutting down, or a test client
            # cancelling right after the close) the machine must still be recorded offline, or it
            # stays "online" until the offline timeout.
            with anyio.CancelScope(shield=True):
                await run_in_threadpool(_db_call, _went_away, node_id)


async def _serve(ws: WebSocket, conn: Connection, node_id: int, ip: str, *, sessions: bool = False) -> None:
    workloads = FEATURE_WORKLOADS in conn.features
    kick = asyncio.create_task(conn.kick.wait())
    recv = dirty = out = renew = None
    # Revisions order the desired lists on one connection. They start from the clock, not from 0, so
    # a new connection (after a network drop or a server restart) always counts above the old one:
    # agents up to 1.2.0 keep the highest revision they saw across connections and drop any lower
    # list without a word, so they took no new work until the count caught up.
    revision = time.time_ns() // 1_000_000
    ignored: set[str] = set()  # message types this server does not know, already warned about
    certified = 0.0            # 1.4.5: when this connection last got a certificate (monotonic)
    try:
        while True:
            if recv is None:
                recv = asyncio.create_task(ws.receive())
            if workloads and dirty is None:
                dirty = asyncio.create_task(conn.dirty.wait())
            if workloads and out is None:
                out = asyncio.create_task(conn.outbox.get())
            if sessions and renew is None:
                renew = asyncio.create_task(asyncio.sleep(agentkey.SESSION_RENEW))
            done, _ = await asyncio.wait({t for t in (recv, kick, dirty, out, renew) if t is not None},
                                         return_when=asyncio.FIRST_COMPLETED)
            if kick in done:
                try:
                    await ws.close(code=conn.code or CLOSE_REVOKED, reason=conn.reason[:120])
                except RuntimeError:
                    pass
                return
            if dirty in done:
                dirty = None
                conn.dirty.clear()
                revision += 1
                desired = await run_in_threadpool(_db_call, _desired, node_id, revision)
                if desired is None:
                    await _error_close(ws, CLOSE_REVOKED, "revoked", "This machine was revoked.")
                    return
                await ws.send_json(desired)
            if out in done:
                item, out = out.result(), None
                await ws.send_json(item)
            if renew in done:
                renew = None
                if await run_in_threadpool(_db_call, _live_node, node_id) is None:
                    await _error_close(ws, CLOSE_REVOKED, "revoked", "This machine was revoked.")
                    return
                token, ttl = agentkey.sessions.issue(node_id)
                await ws.send_json({"v": PROTOCOL_VERSION, "type": "session_token", "token": token,
                                    "expires_in": ttl})
            if recv not in done:
                continue
            message, recv = recv.result(), None
            if message["type"] == "websocket.disconnect":
                return
            text = message.get("text")
            if text is None or len(text) > MAX_MESSAGE_BYTES:
                await _error_close(ws, CLOSE_BAD_MESSAGE, "bad_message", "Send JSON text messages under 512 KB.")
                return
            kind = None
            try:
                kind = json.loads(text).get("type")
                if kind == "heartbeat":
                    ok = await run_in_threadpool(_db_call, _heartbeat, node_id, _parse(text, HeartbeatIn), ip)
                elif kind == "inventory":
                    ok = await run_in_threadpool(_db_call, _inventory, node_id, _parse(text, InventoryMsgIn), ip)
                elif kind == "status" and workloads:
                    changed = await run_in_threadpool(_db_call, _status, node_id, _parse(text, StatusIn))
                    ok = changed is not None
                    if changed:
                        conn.dirty.set()
                elif kind == "gpu_check" and workloads:
                    ok = await run_in_threadpool(_db_call, _gpu_check, node_id, _parse(text, GpuCheckIn))
                elif kind == "logs" and workloads:
                    answer = _parse(text, LogsIn)
                    conn.answer(answer.request_id, answer.model_dump())
                    ok = True
                elif kind == "cache_removed" and workloads:
                    removed = _parse(text, CacheRemovedIn)
                    ok = True
                    if removed.model_cache is not None:
                        ok = await run_in_threadpool(_db_call, _cache, node_id, removed.model_cache)
                    conn.answer(removed.request_id, removed.model_dump())
                elif kind == "image_loaded" and workloads:
                    loaded = _parse(text, ImageLoadedIn)
                    ok = True
                    if loaded.ok and loaded.images:
                        await run_in_threadpool(_db_call, _images_kept, node_id, loaded)
                    conn.answer(loaded.request_id, loaded.model_dump())
                elif kind == "relay_sent" and workloads:
                    sent = _parse(text, RelaySentIn)
                    ok = True
                    conn.answer(sent.request_id, sent.model_dump())
                elif kind == "cert_request" and workloads and FEATURE_GUARD_TLS in conn.features:
                    asked = _parse(text, CertRequestIn)
                    ok = True
                    if certified and time.monotonic() - certified < replica_tls.ISSUE_EVERY:
                        answer = {"ok": False, "code": "too_often",
                                  "reason": f"one certificate per {replica_tls.ISSUE_EVERY:g} s on a connection"}
                    else:
                        answer = await run_in_threadpool(_db_call, _issue, node_id, asked.csr)
                        if answer is None:
                            ok = False
                        elif answer["ok"]:
                            certified = time.monotonic()
                    if answer is not None:
                        await ws.send_json({"v": PROTOCOL_VERSION, "type": "certificate",
                                            "request_id": asked.request_id, **answer})
                elif kind in ("image_listed", "image_saved", "image_removed") and workloads:
                    said = _parse(text, {"image_listed": ImageListedIn, "image_saved": ImageSavedIn,
                                         "image_removed": ImageRemovedIn}[kind])
                    ok = True
                    if kind != "image_saved" and said.ok:  # 1.4.3 (#140): the listing the server keeps
                        await run_in_threadpool(_db_call, _images_kept, node_id, said)
                    conn.answer(said.request_id, said.model_dump())
                elif isinstance(kind, str) and kind not in AGENT_MESSAGES:
                    # 1.4.5 (#170): a newer agent's message this server does not know. Ignored, with one warning
                    # per kind and connection; refused, the agent would reconnect and send it again forever.
                    if kind not in ignored and len(ignored) < 16:
                        ignored.add(kind)
                        log.warning("Machine %s sent a message this server does not know (%r); ignored. "
                                    "A newer agent? Update the server.", node_id, kind[:40])
                    ok = True
                else:
                    raise ValueError(f"message type {kind!r} not expected here")
            except _ProtocolMismatch:
                await _error_close(ws, CLOSE_PROTOCOL, "protocol_unsupported", "Protocol version changed mid-connection.")
                return
            except (ValueError, ValidationError, AttributeError) as e:
                _refused(node_id, kind, e)
                await _error_close(ws, CLOSE_BAD_MESSAGE, "bad_message", f"Message refused ({type(e).__name__}).")
                return
            if not ok:
                await _error_close(ws, CLOSE_REVOKED, "revoked", "This machine was revoked.")
                return
    finally:
        for t in (kick, recv, dirty, out, renew):
            if t is not None:
                t.cancel()
