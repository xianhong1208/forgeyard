"""Database side of the agent protocol: join, authenticate, apply hello / heartbeat / inventory."""

from __future__ import annotations

import logging
import re
import secrets
from datetime import datetime, timedelta
from typing import Optional

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session as DbSession

from forgeyard import audit
from forgeyard.db import Accelerator, Deployment, JoinToken, Node, Replica, Workload, as_utc, utcnow
from forgeyard.machines.messages import HelloIn, InventoryIn, MetricIn
from forgeyard.security.sessions import token_hash

log = logging.getLogger("forgeyard.machines")

JOIN_TOKEN_TTL = timedelta(minutes=15)
JOIN_TOKEN_PREFIX = "fyj_"
CREDENTIAL_PREFIX = "fym_"
_NAME_RE = re.compile(r"[^A-Za-z0-9._-]+")


# ------------------------------------------------------------------ join tokens
def issue_join_token(db: DbSession, created_by: str) -> tuple[str, JoinToken]:
    token = JOIN_TOKEN_PREFIX + secrets.token_urlsafe(32)
    row = JoinToken(id=token_hash(token), created_by=created_by, expires_at=utcnow() + JOIN_TOKEN_TTL)
    db.add(row)
    db.flush()
    return token, row


BOOTSTRAP_BY = "BOOTSTRAP_JOIN_TOKEN"   # created_by of its row; account names are lower case, so it is never one
_BOOTSTRAP_RE = re.compile(r"^fyj_[A-Za-z0-9_-]{32,180}$")


class BootstrapTokenError(RuntimeError):
    """BOOTSTRAP_JOIN_TOKEN cannot be accepted: the server does not start (the message never holds the token)."""


def arm_bootstrap_token(db: DbSession, token: str, now: Optional[datetime] = None) -> None:
    """1.6.7 (#378): BOOTSTRAP_JOIN_TOKEN, the single-host install's join token, which the server and its agent read
    from the same .env. It is an ordinary join token row (only its hash is stored, created_by BOOTSTRAP_BY), so
    joining, single use, cancelling and the audit trail are the ones every join token has. The rules, at each start:

    - unset: nothing happens (an earlier unused row just expires);
    - first seen, on a server without machines: stored, valid for JOIN_TOKEN_TTL from this start;
    - first seen, on a server that already has machines: refused (it is for a new install only);
    - the same token, unused: valid for JOIN_TOKEN_TTL from this start again (the stack was restarted before its
      agent got in);
    - the same token, used or cancelled: not accepted again; a machine that lost its state must get a join token
      on the Machines page;
    - another token while the stored one is unused: the new one replaces it;
    - another token after the stored one was used or cancelled: refused, naming the machine that used it.

    Commits. Raises BootstrapTokenError; nothing here ever logs the token."""
    if not token:
        return
    if not _BOOTSTRAP_RE.match(token):
        raise BootstrapTokenError(
            "BOOTSTRAP_JOIN_TOKEN must be fyj_ followed by at least 32 letters, digits, '-' or '_' (compose/install.sh "
            "writes one). Remove it to start without it.")
    now = now or utcnow()
    wanted = token_hash(token)
    rows = db.scalars(select(JoinToken).where(JoinToken.created_by == BOOTSTRAP_BY)).all()
    same = next((r for r in rows if r.id == wanted), None)
    if same is not None:
        if same.used_at is None:
            same.expires_at = now + JOIN_TOKEN_TTL
            db.commit()
            log.info("BOOTSTRAP_JOIN_TOKEN admits one machine until %s UTC.", same.expires_at.strftime("%H:%M"))
        else:
            log.info("BOOTSTRAP_JOIN_TOKEN was %s on %s and is not accepted again. Add machines on the Machines page.",
                     _bootstrap_outcome(db, same), as_utc(same.used_at).date())
        return
    spent = [r for r in rows if r.used_at is not None]
    if spent:
        raise BootstrapTokenError(
            f"BOOTSTRAP_JOIN_TOKEN is not the one this server took on its first start, which was "
            f"{_bootstrap_outcome(db, spent[0])} on {as_utc(spent[0].used_at).date()}. It admits only the first machine "
            "of a new install. Set it back or remove it (a machine that joined keeps its credential), and add other "
            "machines on the Machines page.")
    if rows:
        for r in rows:
            db.delete(r)
        log.warning("BOOTSTRAP_JOIN_TOKEN changed before any machine used it: the new value replaces the old one.")
    else:
        machines = db.scalar(select(func.count()).select_from(Node)) or 0
        if machines:
            raise BootstrapTokenError(
                f"BOOTSTRAP_JOIN_TOKEN is only for a new install, and this server already has {machines} machine(s). "
                "Remove it and add machines on the Machines page.")
    row = JoinToken(id=wanted, created_by=BOOTSTRAP_BY, expires_at=now + JOIN_TOKEN_TTL)
    db.add(row)
    db.commit()
    log.info("BOOTSTRAP_JOIN_TOKEN admits one machine until %s UTC.", row.expires_at.strftime("%H:%M"))


def _bootstrap_outcome(db: DbSession, row: JoinToken) -> str:
    if row.node_id is None:
        return "cancelled"
    node = db.get(Node, row.node_id)
    return f"used by the machine {node.name!r}" if node is not None else "used by a machine that was removed since"


def live_join_tokens(db: DbSession) -> list[JoinToken]:
    now = utcnow()
    rows = db.scalars(select(JoinToken).where(JoinToken.used_at.is_(None)).order_by(JoinToken.created_at.desc())).all()
    return [r for r in rows if now < as_utc(r.expires_at)]


def redeem_join_token(db: DbSession, token: Optional[str], now: Optional[datetime] = None) -> Optional[JoinToken]:
    """Use a join token up. None if it is unknown, used or expired. Single use even under races:
    the UPDATE only succeeds for the request that flips used_at from NULL."""
    if not token:
        return None
    now = now or utcnow()
    row = db.get(JoinToken, token_hash(token.strip()))
    if row is None or row.used_at is not None or now >= as_utc(row.expires_at):
        return None
    flipped = db.execute(
        update(JoinToken).where(JoinToken.id == row.id, JoinToken.used_at.is_(None)).values(used_at=now)
    ).rowcount
    if flipped != 1:
        return None
    db.refresh(row)
    return row


# ------------------------------------------------------------------ machines
def clean_name(raw: Optional[str]) -> str:
    name = _NAME_RE.sub("-", (raw or "").strip()).strip("-.")[:64]
    return name or "machine"


def unique_name(db: DbSession, raw: Optional[str]) -> str:
    base = clean_name(raw)
    taken = set(db.scalars(select(Node.name)).all())
    if base not in taken:
        return base
    n = 2
    while f"{base}-{n}" in taken:
        n += 1
    return f"{base}-{n}"


def create_node(db: DbSession, *, name: Optional[str], hostname: Optional[str], agent_version: Optional[str],
                protocol: int, ip: Optional[str], public_key: Optional[str] = None) -> tuple[Optional[str], Node]:
    """A new machine. With `public_key` (1.7.1, #466) it is identified by that key alone and gets no bearer
    credential (None is returned in its place)."""
    credential = None if public_key else CREDENTIAL_PREFIX + secrets.token_urlsafe(32)
    node = Node(name=unique_name(db, name or hostname), hostname=(hostname or "")[:255] or None,
                credential_hash=token_hash(credential) if credential else None, public_key=public_key,
                status="offline", agent_version=(agent_version or "")[:32] or None,
                protocol=protocol, ip=ip, labels={}, runtimes=[], platform={}, collectors={})
    db.add(node)
    db.flush()
    return credential, node


def is_live(node: Optional[Node]) -> bool:
    """Not revoked or removed: the machine holds a bearer credential or a key pair (1.7.1)."""
    return (node is not None and node.revoked_at is None and node.status != "revoked"
            and (node.credential_hash is not None or node.public_key is not None))


def key_required() -> bool:
    """1.7.1 (#466): AGENT_KEY_REQUIRED, every bearer credential refused."""
    from forgeyard.config import get_settings

    return bool(get_settings().agent_key_required)


def authenticate_bearer(db: DbSession, credential: Optional[str]) -> Optional[Node]:
    """The machine this long-lived bearer credential belongs to, or None (unknown, revoked, removed, replaced by a key
    pair, or refused altogether by AGENT_KEY_REQUIRED)."""
    if not credential or key_required():
        return None
    node = db.scalar(select(Node).where(Node.credential_hash == token_hash(credential.strip())))
    return node if is_live(node) else None


def authenticate(db: DbSession, credential: Optional[str]) -> Optional[Node]:
    """The machine behind a bearer token on the relay, upload and tunnel requests: a session token its stream got
    (1.7.1, agentkey.sessions) or its bearer credential. None: unknown, expired, revoked or removed."""
    if not credential:
        return None
    from forgeyard.machines import agentkey

    if credential.strip().startswith(agentkey.SESSION_PREFIX):
        node_id = agentkey.sessions.node_of(credential)
        node = db.get(Node, node_id) if node_id is not None else None
        return node if is_live(node) else None
    return authenticate_bearer(db, credential)


def authenticate_key(db: DbSession, fields: dict, host: str) -> tuple[Optional[Node], Optional[str]]:
    """1.7.1 (#466): (the machine that signed this stream's challenge, None) or (None, why not: agentkey.check_proof's
    reasons). `fields`: agentkey.parse_authorization."""
    from forgeyard.machines import agentkey

    node = db.get(Node, fields["node"])
    reason = agentkey.check_proof(node.public_key if is_live(node) else None, fields, host)
    return (node, None) if reason is None else (None, reason)


def register_key(db: DbSession, node: Node, offer, host: str, ip: Optional[str]) -> Optional[str]:
    """1.7.1 (#466): a machine connected with its bearer credential offers its public key (messages.AgentKeyIn) with a
    signed challenge, checked exactly as a key sign-in is, against the Host header of this connection. Only when it
    passes does the key replace the credential (a copy of credential.json stops working): a proxy that rewrites the
    Host header would refuse every later key sign-in, and the machine would be locked out with no credential. None
    when registered, else why not (agentkey.check_proof's reasons, or public_key_in_use: another machine holds the
    key, a copied state directory that joined twice); then nothing changes and the machine keeps its credential."""
    from forgeyard.machines import agentkey

    if offer.nonce is None or offer.issued_at is None or offer.signature is None:
        reason = agentkey.NO_PROOF
    else:
        reason = agentkey.check_proof(offer.public_key, {"node": node.id, "nonce": offer.nonce, "ts": offer.issued_at,
                                                         "sig": offer.signature, "host": offer.host}, host)
    if reason is None and db.scalar(select(Node.id).where(Node.public_key == offer.public_key, Node.id != node.id)):
        reason = "public_key_in_use"
    if reason is not None:
        log.warning("Machine %r offered its key pair, but the server did not register it (%s); it keeps its bearer "
                    "credential.%s", node.name, reason,
                    " " + agentkey.host_mismatch_text(host, offer.host) if reason == agentkey.HOST_MISMATCH else "")
        return reason
    node.public_key = offer.public_key
    node.credential_hash = None
    audit.record(db, "machine.key_registered", actor_name="agent", target=node.name, machine_id=node.id, ip=ip)
    log.info("Machine %r now holds a key pair; its bearer credential no longer works.", node.name)
    return None


def revoke(db: DbSession, node: Node, by: str) -> None:
    node.credential_hash = None
    node.public_key = None
    node.revoked_at = utcnow()
    node.revoked_by = by
    node.status = "revoked"
    db.flush()


# ------------------------------------------------------------------ inventory
def carry_over_keys(db: DbSession, node: Node, inventory: InventoryIn, existing: dict[str, Accelerator]) -> dict:
    """A card the agent now reports under a new key keeps its row, its allowlist entry, its
    deployments' GPU choice (1.7.0) and its replicas' claims, when the agent names the old key in detail.aliases (an AMD card that an
    agent up to 1.1.0 keyed by a UUID shared by every card of its model, now keyed by its PCI
    address). Only a key that disappears from this inventory, of the same vendor, claimed by
    exactly one card is carried over; anything ambiguous is left alone, so the allowlist fails
    closed as for a swapped card. Returns {old key: new key}."""
    reported = {item.key for item in inventory.accelerators}
    claims: dict[str, list] = {}
    for item in inventory.accelerators:
        aliases = (item.detail or {}).get("aliases")
        if item.key in existing or not isinstance(aliases, list):
            continue
        for alias in aliases[:16]:
            row = existing.get(alias) if isinstance(alias, str) else None
            if row is not None and alias not in reported and row.vendor == item.vendor:
                claims.setdefault(alias, []).append(item.key)
    renamed: dict[str, str] = {}
    for old, new in claims.items():
        if len(set(new)) == 1 and new[0] not in renamed.values():
            renamed[old] = new[0]
    if not renamed:
        return renamed
    for old, new in renamed.items():
        row = existing.pop(old)
        row.key = new
        existing[new] = row
    if node.gpu_allowlist is not None:
        node.gpu_allowlist = list(dict.fromkeys(renamed.get(k, k) for k in node.gpu_allowlist))
    for r in db.scalars(select(Replica).where(Replica.node_id == node.id, Replica.final.is_(False))).all():
        if any(g.get("key") in renamed for g in r.gpus or []):
            r.gpus = [dict(g, key=renamed.get(g.get("key"), g.get("key"))) for g in r.gpus]
    # 1.7.0 (#433): and the GPU choice of the deployments pinned to this machine.
    for d in db.scalars(select(Deployment).join(Workload, Deployment.workload_id == Workload.id)).all():
        if d.gpu_keys and (d.workload.spec or {}).get("machine_id") == node.id and any(k in renamed for k in d.gpu_keys):
            d.gpu_keys = list(dict.fromkeys(renamed.get(k, k) for k in d.gpu_keys))
    audit.record(db, "machine.gpu_keys_changed", actor_name="agent", target=node.name, machine_id=node.id,
                 keys=renamed)
    log.info("%s reports %d card(s) under a new key; kept their allowlist entries: %s", node.name, len(renamed),
             ", ".join(f"{o} -> {n}" for o, n in renamed.items()))
    return renamed


def apply_inventory(db: DbSession, node: Node, inventory: InventoryIn) -> None:
    now = utcnow()
    existing = {a.key: a for a in node.accelerators}
    renamed = carry_over_keys(db, node, inventory, existing)
    from forgeyard.machines import gpu_changes

    gpu_changes.track(db, node, inventory, renamed, now)  # 1.5.4: cards added or removed since the last report
    seen: set[str] = set()
    for position, item in enumerate(inventory.accelerators):
        if item.key in seen:
            continue  # a duplicate key would break the unique index; keep the first
        seen.add(item.key)
        row = existing.get(item.key)
        if row is None:
            row = Accelerator(node_id=node.id, key=item.key)
            node.accelerators.append(row)
        row.position = position
        row.vendor = item.vendor
        row.index = item.index
        row.model = item.model or "Unknown"
        row.arch = item.arch
        row.uuid = item.uuid
        row.vram_total = item.vram_total
        row.vram_free = item.vram_free
        row.vram_used = item.vram_used
        row.unified_memory = item.unified_memory
        row.driver = item.driver
        row.utilization = item.utilization
        row.temperature = item.temperature
        # The card's health (heartbeats since 1.6.9) is not part of an inventory: keep it across one.
        health = (row.detail or {}).get("health")
        row.detail = {**item.detail, "health": health} if health else item.detail
        row.updated_at = now
    for key, row in existing.items():
        if key not in seen:
            node.accelerators.remove(row)
    node.collectors = {k: v.model_dump(exclude_none=True) for k, v in inventory.collectors.items()}
    db.flush()


def apply_hello(db: DbSession, node: Node, hello: HelloIn, ip: Optional[str]) -> None:
    now = utcnow()
    node.hostname = hello.hostname or node.hostname
    node.agent_version = hello.agent_version
    node.protocol = hello.v
    node.labels = dict(hello.labels)
    node.platform = dict(hello.platform)
    node.runtimes = list(hello.runtimes)
    node.features = list(hello.features)
    listed = (node.runtime_info or {}).get("images")
    from forgeyard.machines.gpu_changes import KEPT_KEYS

    kept = {k: v for k, v in (node.runtime_info or {}).items() if k in KEPT_KEYS}
    node.runtime_info = {**dict(hello.runtime_info), **kept}  # 1.5.4: the GPUs last trusted, and their changes
    if listed is not None:
        # 1.4.3 (#140): the machine's last image listing outlives a reconnect (forgeyard/machines/engineimages.py).
        node.runtime_info["images"] = listed
    if hello.install is not None:
        # 1.4.2 (#121): how the agent runs; admins only see it, as the update command (api/machines.py).
        node.runtime_info["install"] = hello.install
    from forgeyard.machines.gpu_changes import annotate_census

    annotate_census(node.runtime_info)  # 1.5.4: `--gpus "device=…"` limits the agent to some GPUs on purpose
    from forgeyard.models import prefetch

    prefetch.store_cache(db, node, hello.model_cache)
    node.simulated = hello.simulated
    node.ip = ip
    node.connected_at = now
    node.last_heartbeat_at = now
    node.status = "online"
    apply_inventory(db, node, hello.inventory)
    from forgeyard.machines import replica_address

    replica_address.recheck(db, node)  # 1.6.5: what the gateway may dial depends on this connection


REPLICA_MEMORY_KEY = "replica_memory"


def apply_heartbeat(db: DbSession, node: Node, metrics: list[MetricIn], ip: Optional[str],
                    replicas: Optional[list[dict]] = None) -> None:
    now = utcnow()
    if replicas is not None:
        # 1.7.2 (#283): the last reading of each replica's own GPU memory, replaced by every heartbeat that carries one
        # (forgeyard/machines/replica_memory.py). Not a KEPT_KEY: a reconnect drops it until the next heartbeat.
        node.runtime_info = {**(node.runtime_info or {}), REPLICA_MEMORY_KEY: {
            "at": now.isoformat(), "replicas": {r["id"]: {k: v for k, v in r.items() if k != "id"} for r in replicas}}}
    node.last_heartbeat_at = now
    node.status = "online"
    node.ip = ip
    by_key = {a.key: a for a in node.accelerators}
    for m in metrics:
        row = by_key.get(m.key)
        if row is None:
            continue
        for field in ("vram_free", "vram_used", "utilization", "temperature"):
            value = getattr(m, field)
            if value is not None:
                setattr(row, field, value)
        health = card_health((row.detail or {}).get("health"), m, now)
        if health != (row.detail or {}).get("health"):
            row.detail = {**(row.detail or {}), "health": health}   # a new dict: JSON columns track assignment
        row.updated_at = now
    db.flush()


XID_KEEP = timedelta(days=7)   # Xid errors shown on the machine's page and read by the alerts
XID_MAX = 20


def card_health(old: Optional[dict], m: MetricIn, now: datetime) -> Optional[dict]:
    """A card's `detail.health` after one heartbeat (1.6.9, #191): the last ECC and row-remap readings, and the Xid
    errors of the last 7 days (at most 20, newest last). None while the agent reports none of these."""
    h = dict(old or {})
    for field in ("ecc_uncorrected", "rows_pending", "rows_failed"):
        value = getattr(m, field)
        if value is not None:
            h[field] = value
    cutoff = now - XID_KEEP
    xids = [x for x in h.get("xid") or [] if isinstance(x, dict) and _when(x.get("at")) and _when(x["at"]) >= cutoff]
    xids += [{"xid": n, "at": now.isoformat()} for n in m.xid]
    if xids or "xid" in h:
        h["xid"] = xids[-XID_MAX:]
    return h or None


def _when(value) -> Optional[datetime]:
    try:
        return as_utc(datetime.fromisoformat(value))
    except (TypeError, ValueError):
        return None
