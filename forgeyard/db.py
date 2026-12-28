"""Database engine and models.

SQLAlchemy 2 with synchronous sessions: FastAPI runs sync endpoints in its thread
pool, and M0's traffic (sign-in, user admin) is small. Schema changes go through
Alembic (forgeyard/migrations); `create_all` is only used by tests.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Iterator, Optional

from sqlalchemy import (
    JSON,
    BigInteger,
    Boolean,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    SmallInteger,
    String,
    Text,
    UniqueConstraint,
    create_engine,
    event,
    false,
    func,
    text,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship, sessionmaker

from forgeyard.config import get_settings
from forgeyard.security import datadir
from forgeyard.security.crypto import EncryptedText, SpecJSON


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


# Tables whose ids are kept by rows without a foreign key (usage, GPU hours, audit detail, pinned machines, snoozed
# findings): on SQLite they use AUTOINCREMENT, so the id of a deleted row is never given to a new one (1.6.1, #190;
# migration 0024). PostgreSQL's sequences never reuse an id; the option does nothing there.
STABLE_IDS = {"sqlite_autoincrement": True}


class Base(DeclarativeBase):
    pass


class User(Base):
    __tablename__ = "users"
    __table_args__ = STABLE_IDS

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    username: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    email: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    # None until the person sets one (admin-created accounts get a set-password link).
    password_hash: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    role: Mapped[str] = mapped_column(String(16), default="user")          # admin | user (1.7.1, #465)
    status: Mapped[str] = mapped_column(String(16), default="active")      # active | pending | disabled
    # The first account. It cannot be demoted, disabled or deleted, so an admin can never
    # lock everyone out of administration.
    is_owner: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    last_login_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    # Small per-person settings of the web UI ({"onboarding_hidden": true, …}): see
    # forgeyard/api/onboarding.py for the keys that are accepted.
    preferences: Mapped[dict] = mapped_column(JSON, default=dict)
    # What this person's requests may cost at cloud providers per UTC calendar month, in micro-USD,
    # over all their keys and the playground (1.2; forgeyard/gateway/budgets.py). NULL: no budget.
    # Only admins set it.
    budget_micros: Mapped[Optional[int]] = mapped_column(BigInteger, nullable=True)
    # 1.7.1 (#465): an operator of the shared pool (the machines in no team) without being an operator in a team: every
    # install-wide operator from before 1.7.1 (migration 0032), so they keep deploying on the machines they used.
    # Admins turn it off or on; operators of a team use the shared pool without it.
    pool_operator: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())

    sessions: Mapped[list["Session"]] = relationship(back_populates="user", cascade="all, delete-orphan")


class Team(Base):
    """A group of people who share API keys, deployments and a cloud budget (1.6.1, #190). Flat: no team inside
    another, and no organisation above them (one install is one organisation). An install has none until an admin
    makes one, and a key, deployment or usage row without a team works exactly as before."""

    __tablename__ = "teams"
    __table_args__ = STABLE_IDS

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(64), unique=True, index=True)  # like a username: [a-z0-9._-]
    title: Mapped[str] = mapped_column(String(128))                         # shown; admins change it
    # What the team's keys may cost at cloud providers per UTC calendar month, micro-USD (the ledger's scope
    # "team", forgeyard/gateway/budgets.py). NULL: no budget. Only admins set it.
    budget_micros: Mapped[Optional[int]] = mapped_column(BigInteger, nullable=True)
    created_by: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class TeamMember(Base):
    """A person in a team, as a member or a manager (who adds and removes members, makes the team's keys and stops,
    starts and changes its deployments). A person may be in several teams."""

    __tablename__ = "team_members"
    __table_args__ = (UniqueConstraint("team_id", "user_id", name="uq_team_members_team_user"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    team_id: Mapped[int] = mapped_column(ForeignKey("teams.id", ondelete="CASCADE"), index=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    role: Mapped[str] = mapped_column(String(16), default="member")          # member | operator | manager
    added_by: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    added_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    team: Mapped[Team] = relationship()
    user: Mapped["User"] = relationship()


class NodeTeam(Base):
    """A machine in a team (1.7.1, #465): the team's people see it, and the team's deployments place only on its
    machines once it has any. A machine may be in several teams; one in none is seen by admins and operators only.
    Only admins put machines in teams."""

    __tablename__ = "node_teams"
    __table_args__ = (UniqueConstraint("node_id", "team_id", name="uq_node_teams_node_team"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    node_id: Mapped[int] = mapped_column(ForeignKey("nodes.id", ondelete="CASCADE"))
    team_id: Mapped[int] = mapped_column(ForeignKey("teams.id", ondelete="CASCADE"), index=True)
    added_by: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    added_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class Session(Base):
    """A signed-in browser. The cookie carries a random token; only its SHA-256 is stored."""

    __tablename__ = "sessions"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)           # sha256(token) hex
    # What the UI shows and uses to sign one session out; never the token or its hash.
    public_id: Mapped[str] = mapped_column(String(36), unique=True, default=lambda: str(uuid.uuid4()))
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    ip: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    user_agent: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    revoked_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    revoked_reason: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    # When this session last proved a second factor (1.6.0, #39): at sign-in with a code, or when its person
    # added an authenticator. NULL: signed in with the password alone.
    mfa_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    # How this session signed in (1.6.0, #39): "password" (with or without a second factor) or "sso" (through the
    # identity provider, which does its own two-factor: these sessions are exempt from required two-factor sign-in).
    auth_method: Mapped[str] = mapped_column(String(16), default="password", server_default="password")
    # Until when this session counts as freshly signed in through the identity provider (5 minutes after the
    # provider's auth_time): it then stands in for the password where one is asked again (the secret-key backup,
    # adding an authenticator). NULL: never.
    fresh_until: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)

    user: Mapped[User] = relationship(back_populates="sessions")


class PasswordLink(Base):
    """A one-time link to set a password (new account or admin reset). Only the hash is stored."""

    __tablename__ = "password_links"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)           # sha256(token) hex
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    used_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)


class MfaFactor(Base):
    """A second factor of an account (1.6.0, #39): an authenticator app (TOTP, RFC 6238)."""

    __tablename__ = "mfa_factors"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    kind: Mapped[str] = mapped_column(String(16), default="totp")                 # totp
    name: Mapped[str] = mapped_column(String(64))
    # The shared secret (base32), encrypted with the server's secret key and bound to this column.
    secret: Mapped[str] = mapped_column(EncryptedText("mfa_factors.secret"))
    # The last time step a code was accepted for: that step and every earlier one never count again.
    last_step: Mapped[Optional[int]] = mapped_column(BigInteger, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    last_used_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)


class RecoveryCode(Base):
    """A single-use code that stands in for an account's second factor. Only its SHA-256 is stored."""

    __tablename__ = "recovery_codes"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    hash: Mapped[str] = mapped_column(String(64))
    used_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)


class LoginChallenge(Base):
    """A sign-in half done: the password was right and the second factor is still to come (5 minutes, 5 tries).
    The browser holds a random token; only its SHA-256 is stored."""

    __tablename__ = "login_challenges"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)           # sha256(token) hex
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    attempts: Mapped[int] = mapped_column(Integer, default=0)


class IdentityProvider(Base):
    """An OpenID Connect provider people sign in through (1.6.0, #39). The community edition keeps one row."""

    __tablename__ = "identity_providers"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    kind: Mapped[str] = mapped_column(String(16), default="oidc")                  # oidc
    name: Mapped[str] = mapped_column(String(64))                                  # "Sign in with <name>"
    issuer: Mapped[str] = mapped_column(String(512))
    client_id: Mapped[str] = mapped_column(String(255))
    # Write-only: never returned, logged or audited. NULL: a public client (PKCE alone).
    client_secret: Mapped[Optional[str]] = mapped_column(EncryptedText("identity_providers.client_secret"),
                                                         nullable=True)
    scopes: Mapped[str] = mapped_column(String(255), default="openid email profile")
    # The ID token claim that carries groups or roles (e.g. "groups"), and {claim value: admin | operator | user}.
    # Both set: each sign-in sets the person's role from the claim (never the owner's).
    role_claim: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    role_mapping: Mapped[dict] = mapped_column(JSON, default=dict)
    # Someone the server does not know yet: "approve" (a pending account an admin approves) or "automatic" (an
    # active account, only for an e-mail address in allowed_domains).
    new_accounts: Mapped[str] = mapped_column(String(16), default="approve")
    allowed_domains: Mapped[list] = mapped_column(JSON, default=list)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    created_by: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class UserIdentity(Base):
    """A person's account at an identity provider, linked to their Forgeyard account (1.6.0, #39). Found by the
    provider's issuer and subject, never by e-mail."""

    __tablename__ = "user_identities"
    __table_args__ = (UniqueConstraint("issuer", "subject", name="uq_user_identities_issuer_subject"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    provider_id: Mapped[int] = mapped_column(ForeignKey("identity_providers.id", ondelete="CASCADE"), index=True)
    issuer: Mapped[str] = mapped_column(String(512))
    subject: Mapped[str] = mapped_column(String(255))
    # The e-mail address the provider gave when the link was made (shown, never used to find the account).
    email: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    last_login_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)


class AuditEvent(Base):
    __tablename__ = "audit_events"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)
    action: Mapped[str] = mapped_column(String(48), index=True)
    actor_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    actor_name: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    target: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    ip: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    detail: Mapped[dict] = mapped_column(JSON, default=dict)

    __table_args__ = (Index("ix_audit_actor_at", "actor_id", "at"),)


class JoinToken(Base):
    """A one-time token an admin hands to a new machine. Only its SHA-256 is stored."""

    __tablename__ = "join_tokens"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)           # sha256(token) hex
    # What the UI shows and uses to cancel a token; never the token or its hash.
    public_id: Mapped[str] = mapped_column(String(36), unique=True, default=lambda: str(uuid.uuid4()))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    created_by: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    used_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    node_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)  # the machine it admitted


class Node(Base):
    """A machine, represented by its agent."""

    __tablename__ = "nodes"
    __table_args__ = STABLE_IDS

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(128))
    hostname: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    # sha256 of the machine's credential. NULL once revoked: nothing can match it again.
    credential_hash: Mapped[Optional[str]] = mapped_column(String(64), unique=True, nullable=True)
    # 1.7.1 (#466): the machine's Ed25519 public key (base64url of its 32 bytes); the private key never leaves the
    # machine. A machine holds a key or a bearer credential, never both: registering the key clears credential_hash.
    # NULL once revoked, like credential_hash.
    public_key: Mapped[Optional[str]] = mapped_column(String(64), unique=True, index=True, nullable=True)
    status: Mapped[str] = mapped_column(String(16), default="offline")    # online | offline | revoked
    labels: Mapped[dict] = mapped_column(JSON, default=dict)
    runtimes: Mapped[list] = mapped_column(JSON, default=list)
    platform: Mapped[dict] = mapped_column(JSON, default=dict)              # os, kernel, arch, python
    # Per collector: {"nvidia": {"ok": false, "reason": "..."}, ...}
    collectors: Mapped[dict] = mapped_column(JSON, default=dict)
    # The agent was started with a fixture instead of real hardware (development and tests only).
    simulated: Mapped[bool] = mapped_column(Boolean, default=False)
    agent_version: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    protocol: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    ip: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    joined_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    connected_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    last_heartbeat_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    revoked_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    revoked_by: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    # Which accelerators Forgeyard may assign, by key. NULL: all of them. A key that disappears
    # from the inventory (card swapped) is simply not allowed any more: it fails closed.
    gpu_allowlist: Mapped[Optional[list]] = mapped_column(JSON, nullable=True)
    # What the agent can run with ({"process": {...}, "container": {...}}), from its hello.
    runtime_info: Mapped[dict] = mapped_column(JSON, default=dict)
    # Protocol features the agent declared ("workloads", "models"). An M1 agent declares none.
    features: Mapped[list] = mapped_column(JSON, default=list)
    # The agent's model cache (M3): {"ok", "free_bytes", "cached": [cache keys]}.
    model_cache: Mapped[dict] = mapped_column(JSON, default=dict)
    # 1.4 (issue #35): how this machine fetches models, engines and images: "auto" (directly, and through
    # the server after a network failure), "server" (always through the server) or "direct" (never through
    # it). Set by admins only. Stored now; relaying through the server comes in a later 1.4 change.
    fetch_via: Mapped[str] = mapped_column(String(16), default="auto", server_default="auto")
    # 1.7.0 (#194): how the gateway reaches its replicas: "auto", "tunnel" or "direct" (protocol.REACH_VIA).
    reach_via: Mapped[str] = mapped_column(String(16), default="auto", server_default="auto")

    accelerators: Mapped[list["Accelerator"]] = relationship(
        back_populates="node", cascade="all, delete-orphan", order_by="Accelerator.position"
    )


class Accelerator(Base):
    """One card (or the CPU, so CPU-only machines go through the same scheduling later)."""

    __tablename__ = "accelerators"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    node_id: Mapped[int] = mapped_column(ForeignKey("nodes.id", ondelete="CASCADE"), index=True)
    # Stable per machine: "<vendor>:<uuid or index>"; heartbeats refer to cards by it.
    key: Mapped[str] = mapped_column(String(160))
    position: Mapped[int] = mapped_column(Integer, default=0)
    vendor: Mapped[str] = mapped_column(String(16))                        # nvidia | amd | cpu
    index: Mapped[int] = mapped_column(Integer, default=0)
    model: Mapped[str] = mapped_column(String(160))
    # CUDA compute capability ("8.0") or the AMD gfx target ("gfx1151"); the CPU's machine arch.
    arch: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    uuid: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    # Bytes. For the CPU row: system RAM. For a unified-memory APU: the GPU-usable pool.
    vram_total: Mapped[Optional[int]] = mapped_column(BigInteger, nullable=True)
    vram_free: Mapped[Optional[int]] = mapped_column(BigInteger, nullable=True)
    vram_used: Mapped[Optional[int]] = mapped_column(BigInteger, nullable=True)
    unified_memory: Mapped[bool] = mapped_column(Boolean, default=False)
    driver: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    utilization: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)  # percent
    temperature: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)  # degrees C
    detail: Mapped[dict] = mapped_column(JSON, default=dict)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    node: Mapped[Node] = relationship(back_populates="accelerators")

    __table_args__ = (Index("ix_accelerators_node_key", "node_id", "key", unique=True),)


class Workload(Base):
    """Something to run: a service or a task. Its spec never changes after creation. Since 1.5.3 (#89) every
    workload is a model deployment's (runtime "model"); apps, the others, were removed."""

    __tablename__ = "workloads"
    __table_args__ = STABLE_IDS

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(48), unique=True)
    kind: Mapped[str] = mapped_column(String(16))                         # service | task
    runtime: Mapped[str] = mapped_column(String(16))                      # container | process | model
    # Environment values are stored encrypted (forgeyard/security/crypto.py); code sees plain values.
    spec: Mapped[dict] = mapped_column(SpecJSON("workloads.spec"))
    desired_state: Mapped[str] = mapped_column(String(16), default="running")  # running | stopped | asleep (1.5.0)
    # Bumped on every (re)start: the agent replaces a replica whose generation differs.
    generation: Mapped[int] = mapped_column(Integer, default=1)
    owner_id: Mapped[Optional[int]] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_by: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    replicas: Mapped[list["Replica"]] = relationship(
        back_populates="workload", cascade="all, delete-orphan", order_by="Replica.ordinal"
    )


class Replica(Base):
    """One copy of a workload, placed on one machine, with the state its agent reports."""

    __tablename__ = "replicas"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    # What the agent knows it by, and the label on its container. Random, so a reinstalled server
    # never collides with what an agent still runs from before.
    uid: Mapped[str] = mapped_column(String(32), unique=True, default=lambda: uuid.uuid4().hex)
    workload_id: Mapped[int] = mapped_column(ForeignKey("workloads.id", ondelete="CASCADE"), index=True)
    ordinal: Mapped[int] = mapped_column(Integer, default=0)
    node_id: Mapped[Optional[int]] = mapped_column(ForeignKey("nodes.id", ondelete="SET NULL"), nullable=True, index=True)
    generation: Mapped[int] = mapped_column(Integer, default=1)
    # [{"key", "vendor", "index", "uuid", "pci_bus_id", "model"}] — assigned exclusively.
    gpus: Mapped[list] = mapped_column(JSON, default=list)
    # pending | starting | running | healthy | unhealthy | backoff | exited | failed | stopping | stopped
    state: Mapped[str] = mapped_column(String(16), default="pending")
    reason: Mapped[Optional[str]] = mapped_column(String(400), nullable=True)
    exit_code: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    attempt: Mapped[int] = mapped_column(Integer, default=0)
    restarts: Mapped[int] = mapped_column(Integer, default=0)
    # The agent will not act on it again (a task that ended, a service that may not restart):
    # it leaves the desired state and its resources are free.
    final: Mapped[bool] = mapped_column(Boolean, default=False)
    pid: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    container: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    # [{"name", "port", "host_port", "address"}]
    ports: Mapped[list] = mapped_column(JSON, default=list)
    started_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    # The last lines of output the agent sent when the replica ended (shown once it is gone).
    log_tail: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    # Model deployments (M3): the spec rendered for the machine and recipe variant it was placed
    # with (sent instead of the workload's), the model to fetch, a process engine to fetch, the
    # VRAM reserved on each of its GPUs (or RAM for a CPU replica), and download progress.
    spec: Mapped[Optional[dict]] = mapped_column(JSON, nullable=True)
    model: Mapped[Optional[dict]] = mapped_column(JSON, nullable=True)
    engine: Mapped[Optional[dict]] = mapped_column(JSON, nullable=True)
    vram: Mapped[Optional[int]] = mapped_column(BigInteger, nullable=True)
    download: Mapped[Optional[dict]] = mapped_column(JSON, nullable=True)
    # When it last became ready (healthy, or running without a health check). Until the agent's
    # free-memory numbers are newer than this, its reservation still counts as not yet in use.
    ready_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    # The replica's internal key (M4): generated when a model replica is placed, so a new placement
    # (a restart from the UI, a move to another machine) gets a new one. The agent hands it to the
    # engine through the environment and the gateway sends it upstream; it never leaves the server
    # otherwise (not in the API, the spec, events or logs). Stored encrypted.
    secret: Mapped[Optional[str]] = mapped_column(EncryptedText("replicas.secret"), nullable=True)

    workload: Mapped[Workload] = relationship(back_populates="replicas")
    node: Mapped[Optional[Node]] = relationship()


class WorkloadEvent(Base):
    """What happened to a workload: created, placed, started, exited, stopped… (its detail page)."""

    __tablename__ = "workload_events"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    workload_id: Mapped[int] = mapped_column(ForeignKey("workloads.id", ondelete="CASCADE"), index=True)
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    replica: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)  # ordinal
    kind: Mapped[str] = mapped_column(String(32))
    message: Mapped[str] = mapped_column(String(500))


class CatalogModel(Base):
    """A model in the catalog: where it comes from (pinned), what it is, and what the estimator
    needs (from inspecting it once, when it was added)."""

    __tablename__ = "models"
    __table_args__ = STABLE_IDS

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(64), unique=True)
    title: Mapped[Optional[str]] = mapped_column(String(120), nullable=True)
    source: Mapped[str] = mapped_column(String(1024))                     # hf://org/name | https://… | local://…
    kind: Mapped[str] = mapped_column(String(8))                          # hf | url | local
    ref: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)       # what was asked: main, a tag
    revision: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)   # the commit it is pinned to
    file: Mapped[Optional[str]] = mapped_column(String(512), nullable=True)      # the GGUF file
    format: Mapped[str] = mapped_column(String(16))                       # safetensors | gguf | ctranslate2 | onnx | diffusers
    task: Mapped[str] = mapped_column(String(16))                         # chat | embed | rerank | asr | tts | image | video | detect | segment | depth | image-classify | classify | adapter (1.7.2)
    meta: Mapped[dict] = mapped_column(JSON, default=dict)
    # Extra engine arguments per recipe (e.g. Qwen3-Reranker's --hf-overrides for vllm-pooling).
    engine_args: Mapped[dict] = mapped_column(JSON, default=dict)
    size_bytes: Mapped[int] = mapped_column(BigInteger, default=0)
    created_by: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    # 1.7.2 (#471): a LoRA adapter (task "adapter") names the catalog model it was trained on; a deployment of that
    # model serves it. NULL for every other model. A base model that adapters name cannot be removed.
    base_model_id: Mapped[Optional[int]] = mapped_column(ForeignKey("models.id"), index=True, nullable=True)

    base: Mapped[Optional["CatalogModel"]] = relationship(remote_side=[id])


class CustomRecipe(Base):
    """A recipe an admin added (the built-in ones ship as files with Forgeyard)."""

    __tablename__ = "recipes"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(40), unique=True)
    yaml: Mapped[str] = mapped_column(Text)
    created_by: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class Deployment(Base):
    """A model served with a recipe: expands into one service workload and one gateway route."""

    __tablename__ = "deployments"
    __table_args__ = STABLE_IDS

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(48), unique=True)
    model_id: Mapped[int] = mapped_column(ForeignKey("models.id", ondelete="RESTRICT"), index=True)
    recipe: Mapped[str] = mapped_column(String(40))
    params: Mapped[dict] = mapped_column(JSON, default=dict)
    served_name: Mapped[str] = mapped_column(String(128))
    workload_id: Mapped[int] = mapped_column(ForeignKey("workloads.id", ondelete="CASCADE"), unique=True)
    # The estimate when it was created: {"method", "device", "per_gpu", "ram", "parts", …}.
    estimate: Mapped[dict] = mapped_column(JSON, default=dict)
    # A Hugging Face token for gated repositories. Only ever sent to the agent that downloads;
    # never returned by the API, logged or audited. Stored encrypted.
    hf_token: Mapped[Optional[str]] = mapped_column(EncryptedText("deployments.hf_token"), nullable=True)
    created_by: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    # 1.6.1 (#190): the team it belongs to: that team's managers may stop, start and change it (admins and operators
    # manage every deployment, as before). NULL: no team (every deployment from before 1.6.1).
    team_id: Mapped[Optional[int]] = mapped_column(ForeignKey("teams.id"), index=True,
                                                   nullable=True)
    # 1.7.0 (#433): the cards of its machine it may use, by accelerator key ("<vendor>:<uuid>", as in the machine's GPU
    # allowlist; never by index, which can change after a reboot). Empty: Automatic (every allowed card), as before.
    gpu_keys: Mapped[list] = mapped_column(JSON, default=list, server_default="[]")

    model: Mapped[CatalogModel] = relationship()
    workload: Mapped[Workload] = relationship()
    team: Mapped[Optional[Team]] = relationship()


class GatewayRoute(Base):
    """A model name the gateway serves (`model` in a /v1 request) and how: its protocol, its targets
    in tiers (RouteTarget), and when a request may move on to the next tier (1.2).

    A deployment creates its own route (`deployment_id`, deleted with it); an admin can add tiers to
    it (a cloud model to spill to) or create routes without one (a cloud-only model)."""

    __tablename__ = "gateway_routes"
    __table_args__ = STABLE_IDS

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    served_name: Mapped[str] = mapped_column(String(128), unique=True)
    api: Mapped[str] = mapped_column(String(32))            # openai-chat | openai-embeddings | rerank | openai-audio | openai-speech | openai-images | openai-videos | vision-detect | vision-segment | vision-depth | vision-classify | classify
    # The deployment this route was created with (NULL: a route an admin made, e.g. cloud only).
    deployment_id: Mapped[Optional[int]] = mapped_column(ForeignKey("deployments.id", ondelete="CASCADE"),
                                                         unique=True, nullable=True)
    # 1.7.2 (#471): a LoRA adapter a deployment serves under its own name: the deployment (which deletes these routes
    # first when it is deleted) and the catalog adapter. NULL on every other route. `deployment_id` stays the
    # deployment's own route only.
    adapter_deployment_id: Mapped[Optional[int]] = mapped_column(ForeignKey("deployments.id"), index=True,
                                                                 nullable=True)
    adapter_id: Mapped[Optional[int]] = mapped_column(ForeignKey("models.id"), index=True, nullable=True)
    # Never leaves your network: cloud targets are not used, whatever a key allows.
    local_only: Mapped[bool] = mapped_column(Boolean, default=False)
    # Spill to the next tier when the prompt (estimated) does not fit a local deployment's context.
    spill_on_long_prompt: Mapped[bool] = mapped_column(Boolean, default=False)
    # How long a request waits for a free local slot before it spills because local is busy.
    wait_ms: Mapped[int] = mapped_column(Integer, default=0)
    created_by: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    targets: Mapped[list["RouteTarget"]] = relationship(
        back_populates="route", cascade="all, delete-orphan", order_by="[RouteTarget.tier, RouteTarget.id]")
    adapter: Mapped[Optional[CatalogModel]] = relationship()


class RouteTarget(Base):
    """Who answers for a route: a local deployment (its ready replicas) or a provider's model.
    Tier 0 is tried first; a request moves to the next tier only before the first byte."""

    __tablename__ = "route_targets"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    route_id: Mapped[int] = mapped_column(ForeignKey("gateway_routes.id", ondelete="CASCADE"), index=True)
    tier: Mapped[int] = mapped_column(Integer, default=0)
    kind: Mapped[str] = mapped_column(String(16))           # local | provider
    deployment_id: Mapped[Optional[int]] = mapped_column(ForeignKey("deployments.id", ondelete="CASCADE"),
                                                         nullable=True, index=True)
    provider_model_id: Mapped[Optional[int]] = mapped_column(ForeignKey("provider_models.id", ondelete="CASCADE"),
                                                             nullable=True, index=True)
    # The `model` a local engine expects (the served name, or the Hugging Face id for speaches).
    # Provider targets use their ProviderModel's upstream name.
    upstream_model: Mapped[Optional[str]] = mapped_column(String(256), nullable=True)
    weight: Mapped[int] = mapped_column(Integer, default=1)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)

    route: Mapped[GatewayRoute] = relationship(back_populates="targets")
    deployment: Mapped[Optional[Deployment]] = relationship()
    provider_model: Mapped[Optional["ProviderModel"]] = relationship()


class Provider(Base):
    """A model API outside Forgeyard, spoken to through its OpenAI-compatible endpoint (1.2): OpenAI,
    Anthropic, Gemini, Azure OpenAI, OpenRouter, or any OpenAI-compatible URL (a vLLM elsewhere)."""

    __tablename__ = "providers"
    __table_args__ = STABLE_IDS

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(64), unique=True)
    kind: Mapped[str] = mapped_column(String(24))           # forgeyard/gateway/quirks.py: KINDS
    base_url: Mapped[str] = mapped_column(String(512))
    # Write-only: never returned, logged, audited or copied; the API shows its last 4 characters.
    api_key: Mapped[Optional[str]] = mapped_column(EncryptedText("providers.api_key"), nullable=True)
    key_last4: Mapped[Optional[str]] = mapped_column(String(8), nullable=True)
    # Extra request headers that are not secret (anthropic-workspace-id, OpenRouter's X-Title).
    headers: Mapped[dict] = mapped_column(JSON, default=dict)
    # Outside your network: counts as cloud for a key's `cloud` setting. False: a server of your
    # own (a vLLM on your VPN), used like a local target.
    external: Mapped[bool] = mapped_column(Boolean, default=True)
    # Plain http and private addresses, for a provider inside your network only (external False).
    allow_http: Mapped[bool] = mapped_column(Boolean, default=False)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    # Seconds to wait for an answer (headers, or the next piece of a stream); NULL: the server's.
    timeout_s: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    # What requests to this provider may cost per UTC calendar month, micro-USD (forgeyard/gateway/
    # budgets.py); NULL: no budget. Admins only.
    budget_micros: Mapped[Optional[int]] = mapped_column(BigInteger, nullable=True)
    created_by: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    models: Mapped[list["ProviderModel"]] = relationship(
        back_populates="provider", cascade="all, delete-orphan", order_by="ProviderModel.upstream_model")


class ProviderModel(Base):
    """One model of a provider that routes may use. Prices are for cost tracking (forgeyard/gateway/
    pricing.py) and budgets: micro-USD per million tokens, NULL while unknown."""

    __tablename__ = "provider_models"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    provider_id: Mapped[int] = mapped_column(ForeignKey("providers.id", ondelete="CASCADE"), index=True)
    # The provider's model name (for Azure: the deployment name).
    upstream_model: Mapped[str] = mapped_column(String(256))
    api: Mapped[str] = mapped_column(String(32))            # openai-chat | openai-embeddings
    display_name: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    context_length: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    # Request parameters to remove on top of the provider kind's own list.
    drop_params: Mapped[list] = mapped_column(JSON, default=list)
    price_input: Mapped[Optional[int]] = mapped_column(BigInteger, nullable=True)
    price_output: Mapped[Optional[int]] = mapped_column(BigInteger, nullable=True)
    price_cache_read: Mapped[Optional[int]] = mapped_column(BigInteger, nullable=True)
    price_cache_write: Mapped[Optional[int]] = mapped_column(BigInteger, nullable=True)
    price_source: Mapped[Optional[str]] = mapped_column(String(16), nullable=True)   # manual | openrouter
    price_checked_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    # The OpenRouter model id whose prices this model takes, once an admin confirmed the match.
    price_ref: Mapped[Optional[str]] = mapped_column(String(256), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    provider: Mapped[Provider] = relationship(back_populates="models")

    __table_args__ = (Index("ix_provider_models_name", "provider_id", "upstream_model", "api", unique=True), STABLE_IDS)


class ApiKey(Base):
    """A key for the gateway (/v1). Only the SHA-256 of the key is stored; the prefix is what
    people see to tell their keys apart."""

    __tablename__ = "api_keys"
    __table_args__ = STABLE_IDS

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    # What the UI and the API use to refer to a key; never the key or its hash.
    public_id: Mapped[str] = mapped_column(String(36), unique=True, default=lambda: str(uuid.uuid4()))
    # The person a personal key belongs to (deleted with them). NULL for a team key (1.6.1, #190): it belongs to its
    # team, and keeps working when the person who made it is disabled or deleted.
    user_id: Mapped[Optional[int]] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True,
                                                   nullable=True)
    # 1.6.1: the team a team key belongs to, fixed when it is made (its usage counts to that team). NULL: a personal
    # key (every key from before 1.6.1). The database refuses to delete a team a key points at (NO ACTION, as
    # RESTRICT; see migration 0022); the API answers 409 team_has_keys while one still works.
    team_id: Mapped[Optional[int]] = mapped_column(ForeignKey("teams.id"), index=True,
                                                   nullable=True)
    # 1.6.1: who made it (username); NULL on keys from before 1.6.1.
    created_by: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    name: Mapped[str] = mapped_column(String(64))
    prefix: Mapped[str] = mapped_column(String(16))                       # "fyk_" + 8 characters
    hash: Mapped[str] = mapped_column(String(64), unique=True)            # sha256(key) hex
    # Served model names this key may call; NULL: every deployment its owner may use.
    models: Mapped[Optional[list]] = mapped_column(JSON, nullable=True)
    # Requests and tokens per minute; NULL: the server's default (admins set defaults and caps).
    rpm: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    tpm: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    # The admin who set that limit on someone else's key (username); NULL: the owner may change it.
    rpm_locked_by: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    tpm_locked_by: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    # May requests with this key go to cloud providers (1.2)? off: never (every key from before 1.2);
    # fallback: only when a route spills from local; on: cloud-only models too.
    cloud: Mapped[str] = mapped_column(String(8), default="off", server_default="off")
    cloud_locked_by: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    # What this key's requests may cost at cloud providers per UTC calendar month, micro-USD
    # (forgeyard/gateway/budgets.py); NULL: no budget. Its owner may set it unless an admin did.
    budget_micros: Mapped[Optional[int]] = mapped_column(BigInteger, nullable=True)
    budget_locked_by: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    expires_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    last_used_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    revoked_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    revoked_by: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)

    user: Mapped[Optional[User]] = relationship()
    team: Mapped[Optional[Team]] = relationship()


class UsageDaily(Base):
    """Gateway traffic per day, source, key, user, model, target and deployment: the Usage page and a deployment's
    numbers. Counted in memory and written every few seconds. Rows outlive keys, users and
    deployments (no foreign keys), so history stays readable. Readers sum rows: one slot may have several."""

    __tablename__ = "usage_daily"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    day: Mapped[str] = mapped_column(String(10))                          # YYYY-MM-DD, UTC
    source: Mapped[str] = mapped_column(String(8))                        # api | console
    key_id: Mapped[int] = mapped_column(Integer, default=0)               # 0: the console
    user_id: Mapped[int] = mapped_column(Integer, default=0)
    username: Mapped[str] = mapped_column(String(64), default="")
    model: Mapped[str] = mapped_column(String(128))                       # the served name asked for
    # Who answered: "local" (a deployment's replica) or "pm:<provider model id>" (1.2), so cost can
    # be priced per provider model later.
    target: Mapped[str] = mapped_column(String(32), default="local", server_default="local")
    # The deployment that answered; None when none did (a cloud target, or refused before one was chosen). Part of the
    # row's slot since 1.7.0 (#458, migration 0030): two local deployments under one served name keep their own rows.
    # Rows from before keep the deployment of the last request of their day.
    deployment_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    requests: Mapped[int] = mapped_column(Integer, default=0)
    errors: Mapped[int] = mapped_column(Integer, default=0)               # answered with a 4xx/5xx
    limited: Mapped[int] = mapped_column(Integer, default=0)              # of which 429 from the key's limits
    prompt_tokens: Mapped[int] = mapped_column(BigInteger, default=0)
    completion_tokens: Mapped[int] = mapped_column(BigInteger, default=0)
    # Of the prompt tokens, read from the provider's prompt cache; of the completion, reasoning.
    cached_tokens: Mapped[int] = mapped_column(BigInteger, default=0, server_default="0")
    reasoning_tokens: Mapped[int] = mapped_column(BigInteger, default=0, server_default="0")
    # Requests that moved on from the first tier (local busy, unavailable or refusing).
    spilled: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    # What the requests cost (forgeyard/gateway/pricing.py), micro-USD: 0 for local targets; the
    # requests whose cost is unknown are counted in `unpriced` and not in cost_micros. Of the priced
    # ones, `cost_reported` took the upstream's own figure and `cost_estimated` assumed what was not
    # reported (cached tokens, a cache price).
    cost_micros: Mapped[int] = mapped_column(BigInteger, default=0, server_default="0")
    unpriced: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    cost_reported: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    cost_estimated: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    # Units of the model kinds added in 1.3 (migration 0012), 0 on rows from before: media items sent
    # in chat (images, audio clips, videos), characters turned into speech, images generated and their
    # size in kilopixels, audio or video produced in milliseconds, request and answer bytes, and the
    # milliseconds a replica was busy with the requests.
    media_items: Mapped[int] = mapped_column(BigInteger, default=0, server_default="0")
    characters: Mapped[int] = mapped_column(BigInteger, default=0, server_default="0")
    images: Mapped[int] = mapped_column(BigInteger, default=0, server_default="0")
    kilopixels: Mapped[int] = mapped_column(BigInteger, default=0, server_default="0")
    media_ms: Mapped[int] = mapped_column(BigInteger, default=0, server_default="0")
    bytes_in: Mapped[int] = mapped_column(BigInteger, default=0, server_default="0")
    bytes_out: Mapped[int] = mapped_column(BigInteger, default=0, server_default="0")
    busy_ms: Mapped[int] = mapped_column(BigInteger, default=0, server_default="0")
    latency_ms_sum: Mapped[int] = mapped_column(BigInteger, default=0)
    # Request counts per latency bucket (forgeyard/gateway/usage.py: BUCKETS_MS), for p50 / p95.
    latency_buckets: Mapped[list] = mapped_column(JSON, default=list)
    # 1.6.1 (#190): the team of the key that made the requests (a key's team is fixed, so the key already decides the
    # row); 0: no team (personal keys, the Playground, and every row from before 1.6.1). Kept when the team goes.
    team_id: Mapped[int] = mapped_column(Integer, default=0, server_default="0")

    __table_args__ = (
        # The deployment as coalesce(deployment_id, 0), so rows without one (None) are one slot too: a plain column
        # would let any number of NULL rows in. SQLite cannot reflect an expression index: a batch-mode rebuild of
        # usage_daily drops it, so a later migration must not rebuild this table in batch mode (see 0030).
        Index("ix_usage_daily_slot", "day", "source", "key_id", "user_id", "model", "target",
              func.coalesce(text("deployment_id"), 0), unique=True),
        Index("ix_usage_daily_user_day", "user_id", "day"),
        Index("ix_usage_daily_deployment_day", "deployment_id", "day"),
        Index("ix_usage_daily_team_day", "team_id", "day"),
    )


class BudgetAlert(Base):
    """A budget passed 80% or 100% in a month (forgeyard/gateway/budgets.py). One row per scope,
    month and threshold, so each alert is written to the audit log once."""

    __tablename__ = "budget_alerts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    scope: Mapped[str] = mapped_column(String(16))                        # key | person | provider | team
    scope_id: Mapped[int] = mapped_column(Integer)
    month: Mapped[str] = mapped_column(String(7))                         # YYYY-MM, UTC
    threshold: Mapped[int] = mapped_column(Integer)                       # 80 | 100
    spent_micros: Mapped[int] = mapped_column(BigInteger, default=0)
    budget_micros: Mapped[int] = mapped_column(BigInteger, default=0)
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    __table_args__ = (Index("ix_budget_alerts_once", "scope", "scope_id", "month", "threshold", unique=True),)


class GpuUsageDaily(Base):
    """GPU time per UTC day, deployment, team, machine and GPU model (1.6.1, #190; forgeyard/workloads/gpu_hours.py):
    what the replicas held, counted by the usage recorder from the moment an engine starts until its reservation is
    freed (not while it downloads, not while its deployment is asleep). Rows outlive deployments, teams and machines (no
    foreign keys), so history stays readable; a deployment that moves to another team starts new rows.

    - gpu_ms: GPU-milliseconds, weighted by the replica's share of each card: an exclusive card counts 1, a shared one
      its reservation ÷ the card's memory (20 GiB of an 80 GiB card: 0.25).
    - ram_mib_ms: a CPU replica's reserved RAM (MiB) × milliseconds (its gpu_ms is 0).
    - busy_ms: of that time, the part with at least one request in flight through this server, weighted like the
      allocation: GPU-milliseconds on GPU rows (busy share = busy_ms ÷ gpu_ms), plain milliseconds on CPU rows."""

    __tablename__ = "gpu_usage_daily"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    day: Mapped[str] = mapped_column(String(10))                          # YYYY-MM-DD, UTC
    deployment_id: Mapped[int] = mapped_column(Integer)
    team_id: Mapped[int] = mapped_column(Integer, default=0)              # 0: no team
    node_id: Mapped[int] = mapped_column(Integer)
    vendor: Mapped[str] = mapped_column(String(16))                       # nvidia | amd | cpu
    gpu_model: Mapped[str] = mapped_column(String(160))                   # the card's model; the CPU's on CPU rows
    gpu_ms: Mapped[int] = mapped_column(BigInteger, default=0)
    ram_mib_ms: Mapped[int] = mapped_column(BigInteger, default=0)
    busy_ms: Mapped[int] = mapped_column(BigInteger, default=0)
    # 1.8.1 (#41): a training job's row has deployment_id 0 and the job's id here; every deployment row has 0. Not null
    # and in the slot: a NULL would make every deployment row a slot of its own to the unique index, and two servers
    # adding to one row (add_to_row) would then insert two.
    # Filled in by the database (no Python default, not fetched back after an insert): an insert that does not name it
    # leaves it out, so a writer of deployment rows works the same on a database before 0036.
    training_job_id: Mapped[int] = mapped_column(Integer, server_default="0")

    __table_args__ = (
        Index("ix_gpu_usage_daily_slot", "day", "deployment_id", "team_id", "node_id", "gpu_model", "training_job_id",
              unique=True),
    )
    __mapper_args__ = {"eager_defaults": False}


class Dataset(Base):
    """A training dataset (1.8.1, #41; forgeyard/training/datasets.py): chat rows (OpenAI's `messages`) checked line by
    line on upload, alpaca rows converted to chat on the way. The content is on disk under the data directory (`path`,
    relative to it; mode 0600), never in the database. It belongs to a team (`team_id`) or, without one, to the person
    who uploaded it (`user_id`). `deleted_at`: deleted, its file gone; the row stays for the jobs that name it."""

    __tablename__ = "datasets"
    __table_args__ = (Index("ix_datasets_owner", "team_id", "user_id"), STABLE_IDS)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    public_id: Mapped[str] = mapped_column(String(40), unique=True)       # ds-<24 letters and digits>, random
    name: Mapped[str] = mapped_column(String(120))
    filename: Mapped[str] = mapped_column(String(255))
    team_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    user_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)  # the owner when there is no team
    created_by: Mapped[str] = mapped_column(String(64))
    format: Mapped[str] = mapped_column(String(16))                       # what was uploaded: chat | alpaca
    rows: Mapped[int] = mapped_column(Integer)
    bytes: Mapped[int] = mapped_column(BigInteger)                        # of the stored (chat) file
    sha256: Mapped[str] = mapped_column(String(64))                       # of the stored (chat) file
    path: Mapped[str] = mapped_column(String(255))                        # datasets/<public id>.jsonl
    report: Mapped[dict] = mapped_column(JSON, default=dict)              # roles counted, the longest row
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    deleted_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    # 1.8.2 (#611): where an import from the Hugging Face Hub came from (forgeyard/training/hubdata.py); all empty for
    # an uploaded file.
    source_repo: Mapped[Optional[str]] = mapped_column(String(200), nullable=True)      # <owner>/<name>
    source_commit: Mapped[Optional[str]] = mapped_column(String(40), nullable=True)     # the commit it was read at
    source_split: Mapped[Optional[str]] = mapped_column(String(200), nullable=True)     # train, <config>/<split>
    source_mapping: Mapped[Optional[dict]] = mapped_column(JSON, nullable=True)         # columns -> chat messages
    source_license: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)    # the card's; empty: none


class TrainingJob(Base):
    """A LoRA/QLoRA fine-tuning job (1.8.1, #41; forgeyard/training/jobs.py), with the field names of OpenAI's
    fine-tuning API. Status: queued, running, succeeded, failed, cancelled (and `pending_approval` only when an
    extension holds it at creation). Placing and running it on a machine is the training dispatcher's (a later
    phase); `workload_id` and `node_id` stay empty until then. Rows outlive teams, people and catalog models (no
    foreign keys there); `base_model` keeps the base's name as it was."""

    __tablename__ = "training_jobs"
    __table_args__ = (Index("ix_training_jobs_owner", "team_id", "user_id"), Index("ix_training_jobs_status", "status"),
                      STABLE_IDS)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    public_id: Mapped[str] = mapped_column(String(40), unique=True)       # ftjob-<24 letters and digits>, random
    suffix: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    base_model_id: Mapped[int] = mapped_column(Integer)
    base_model: Mapped[str] = mapped_column(String(64))
    dataset_id: Mapped[int] = mapped_column(ForeignKey("datasets.id"), index=True)
    valid_dataset_id: Mapped[Optional[int]] = mapped_column(ForeignKey("datasets.id"), nullable=True)
    team_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    user_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)  # the owner when there is no team
    created_by: Mapped[str] = mapped_column(String(64))
    recipe: Mapped[Optional[str]] = mapped_column(String(40), nullable=True)   # the trainer recipe (a later phase)
    method: Mapped[str] = mapped_column(String(8))                        # lora | qlora
    hyperparameters: Mapped[dict] = mapped_column(JSON, default=dict)
    seed: Mapped[int] = mapped_column(Integer)
    meta: Mapped[dict] = mapped_column(JSON, default=dict)                # the client's metadata (`metadata`)
    status: Mapped[str] = mapped_column(String(20))
    preemptible: Mapped[bool] = mapped_column(Boolean, default=True)
    workload_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    node_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    estimate: Mapped[Optional[dict]] = mapped_column(JSON, nullable=True)
    checkpoint_step: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    trained_tokens: Mapped[Optional[int]] = mapped_column(BigInteger, nullable=True)
    adapter_model_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    error: Mapped[Optional[dict]] = mapped_column(JSON, nullable=True)    # {code, message, param}
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    started_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)


class TrainingEvent(Base):
    """What happened to a training job (1.8.1, #41), as OpenAI's fine-tuning events: `seq` counts from 1 per job;
    `type` message or metrics (`data`: step, epoch, loss, …), or system (1.8.1, #603: a sample of the job's GPU
    memory and utilisation, forgeyard/training/system.py; never in the events list)."""

    __tablename__ = "training_events"
    __table_args__ = (Index("ix_training_events_job", "job_id", "seq", unique=True),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    job_id: Mapped[int] = mapped_column(ForeignKey("training_jobs.id", ondelete="CASCADE"))
    seq: Mapped[int] = mapped_column(Integer)
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    level: Mapped[str] = mapped_column(String(8))                         # info | warn | error
    type: Mapped[str] = mapped_column(String(8))                          # message | metrics | system
    message: Mapped[str] = mapped_column(String(1000))
    data: Mapped[Optional[dict]] = mapped_column(JSON, nullable=True)


class RequestLog(Base):
    """One row per gateway request (1.6.3, #40; forgeyard/gateway/requestlog.py): who sent it, which model, where it was
    served, how it ended, its tokens and timings. Metadata only: never the prompt, the output, a header, a query
    string, the OpenAI `user` field or an error's text (only Forgeyard's own error code). Written in batches every few
    seconds; pruned after the retention days. No foreign keys, like usage_daily: rows outlive keys, teams, people,
    deployments and machines. Ids are never reused (AUTOINCREMENT on SQLite) and grow in the order rows were written:
    one writer, one transaction at a time."""

    __tablename__ = "request_log"

    id: Mapped[int] = mapped_column(BigInteger().with_variant(Integer, "sqlite"), primary_key=True)
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True))                    # when the answer ended
    request_id: Mapped[str] = mapped_column(String(26))                              # the answer's X-Request-Id
    source: Mapped[str] = mapped_column(String(8))                                   # api | console
    key_id: Mapped[int] = mapped_column(Integer, default=0)                          # 0: the Playground
    team_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)           # a team key's team
    user_id: Mapped[int] = mapped_column(Integer, default=0)                         # the key's owner, or who is signed in
    endpoint: Mapped[str] = mapped_column(String(24))                                # chat/completions, embeddings, …
    model: Mapped[str] = mapped_column(String(128))                                  # the served name asked for
    deployment_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    node_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)           # the machine that answered
    replica_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    target: Mapped[str] = mapped_column(String(32), default="local")                 # local | pm:<provider model id>
    tier: Mapped[Optional[int]] = mapped_column(SmallInteger, nullable=True)         # the route's tier (0: the first)
    spilled: Mapped[Optional[str]] = mapped_column(String(16), nullable=True)        # why it left the first tier
    stream: Mapped[bool] = mapped_column(Boolean, default=False)
    status: Mapped[int] = mapped_column(SmallInteger)                                # HTTP status (499: client went away)
    error_code: Mapped[Optional[str]] = mapped_column(String(48), nullable=True)     # Forgeyard's own code, never text
    prompt_tokens: Mapped[int] = mapped_column(Integer, default=0)
    completion_tokens: Mapped[int] = mapped_column(Integer, default=0)
    cached_tokens: Mapped[int] = mapped_column(Integer, default=0)
    reasoning_tokens: Mapped[int] = mapped_column(Integer, default=0)
    latency_ms: Mapped[int] = mapped_column(Integer, default=0)
    first_byte_ms: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    wait_ms: Mapped[int] = mapped_column(Integer, default=0)                         # in line, in a queue, for a wake
    bytes_in: Mapped[int] = mapped_column(BigInteger, default=0)
    bytes_out: Mapped[int] = mapped_column(BigInteger, default=0)
    cost_micros: Mapped[int] = mapped_column(BigInteger, default=0)                  # 0 for local targets
    ip: Mapped[Optional[str]] = mapped_column(String(45), nullable=True)             # only while an admin turned it on
    batch_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)          # 1.6.6 (#192): a batch line's batch

    __table_args__ = (
        Index("ix_request_log_at", "at"),
        Index("ix_request_log_key_at", "key_id", "at"),
        Index("ix_request_log_team_at", "team_id", "at"),
        # Only the rows of batch lines: built on a large log without holding its writes (migration 0027).
        Index("ix_request_log_batch", "batch_id", sqlite_where=text("batch_id IS NOT NULL"),
              postgresql_where=text("batch_id IS NOT NULL")),
        STABLE_IDS,
    )


class BatchFile(Base):
    """A file of the Batch API (1.6.6, #192; forgeyard/gateway/batchfiles.py): uploaded to /v1/files with purpose
    `batch`, or written by a batch (`batch_output`: its output and error files). The content is on disk under the data
    directory (`path`, relative to it; mode 0600), never in the database: batch files are prompt and answer content.

    Who may see it: the API key that made it (`owner_key_id`); another key's id answers 404. `user_id` is the key's
    person (NULL for a team key), `team_id` a team key's team. `expires_at` is fixed when it is made (the server's
    retention, or the client's `expires_after` within it). `deleted_at`: deleted by its owner or expired, its content
    gone from disk; the row stays while a batch names it, then is pruned."""

    __tablename__ = "batch_files"
    __table_args__ = (Index("ix_batch_files_owner", "owner_key_id", "created_at"), STABLE_IDS)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    public_id: Mapped[str] = mapped_column(String(40), unique=True)       # file-<24 letters and digits>, random
    owner_key_id: Mapped[int] = mapped_column(Integer)
    user_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    team_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    purpose: Mapped[str] = mapped_column(String(16))                      # batch | batch_output
    filename: Mapped[str] = mapped_column(String(255))
    bytes: Mapped[int] = mapped_column(BigInteger)
    lines: Mapped[int] = mapped_column(Integer)                           # request lines (blank lines not counted)
    sha256: Mapped[str] = mapped_column(String(64))
    path: Mapped[str] = mapped_column(String(255))                        # batches/<public id>.jsonl
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    deleted_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)


class Batch(Base):
    """A batch of requests (1.6.6, #192; /v1/batches): one endpoint and one model, its lines in an input file, its
    results in an output file and an error file, run by the gateway on spare slots of local deployments. No per-line
    rows: a line's state is its line in the output or error file. Who may see it: its API key (`key_id`)."""

    __tablename__ = "batches"
    __table_args__ = (Index("ix_batches_key", "key_id", "created_at"), Index("ix_batches_status", "status"), STABLE_IDS)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    public_id: Mapped[str] = mapped_column(String(40), unique=True)       # batch_<32 hex>, random
    key_id: Mapped[int] = mapped_column(Integer)
    user_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    team_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    endpoint: Mapped[str] = mapped_column(String(32))                     # /v1/chat/completions, …
    model: Mapped[str] = mapped_column(String(128))
    input_file_id: Mapped[int] = mapped_column(ForeignKey("batch_files.id"))
    output_file_id: Mapped[Optional[int]] = mapped_column(ForeignKey("batch_files.id"), nullable=True)
    error_file_id: Mapped[Optional[int]] = mapped_column(ForeignKey("batch_files.id"), nullable=True)
    completion_window: Mapped[str] = mapped_column(String(16))           # 24h, 48h, 7d, …
    # validating | in_progress | finalizing | completed | failed | expired | cancelling | cancelled
    status: Mapped[str] = mapped_column(String(16))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    in_progress_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    finalizing_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    failed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    expired_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    cancelling_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    cancelled_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))  # the end of its completion window
    total: Mapped[int] = mapped_column(Integer, default=0)
    completed: Mapped[int] = mapped_column(Integer, default=0)
    failed: Mapped[int] = mapped_column(Integer, default=0)
    prompt_tokens: Mapped[int] = mapped_column(BigInteger, default=0)
    completion_tokens: Mapped[int] = mapped_column(BigInteger, default=0)
    cached_tokens: Mapped[int] = mapped_column(BigInteger, default=0)
    reasoning_tokens: Mapped[int] = mapped_column(BigInteger, default=0)
    errors: Mapped[Optional[list]] = mapped_column(JSON, nullable=True)  # at most 100 {code, message, param, line}
    # The client's labels (at most 16 pairs). `metadata` is SQLAlchemy's own attribute on a model, hence `meta`.
    meta: Mapped[Optional[dict]] = mapped_column("metadata", JSON, nullable=True)
    woken: Mapped[bool] = mapped_column(Boolean, default=False)          # it woke its deployment (at its start)
    # The client's output_expires_after (seconds after an output or error file is made); None: the server's retention.
    output_expires_seconds: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)


class BackupRun(Base):
    """A backup the server made or tried (1.7.0, #195; forgeyard/backup/): its kind (scheduled, manual, cli, or an
    extension's own), when, whether it worked, the archive's name, size and SHA-256, and `detail` (the error, seconds,
    whether the database was in it). The archives themselves are files in the backup folder."""

    __tablename__ = "backup_runs"
    __table_args__ = STABLE_IDS

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    kind: Mapped[str] = mapped_column(String(16))
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)
    finished_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    ok: Mapped[Optional[bool]] = mapped_column(Boolean, nullable=True)
    file: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    bytes: Mapped[Optional[int]] = mapped_column(BigInteger, nullable=True)
    sha256: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    by: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    detail: Mapped[dict] = mapped_column(JSON, default=dict)


class ServerSetting(Base):
    """Settings admins change at run time (model source allowlists, API key limits)."""

    __tablename__ = "server_settings"

    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    value: Mapped[dict] = mapped_column(JSON, default=dict)
    updated_by: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class NotifyChannel(Base):
    """Where alerts go (1.6.4, #191; forgeyard/notify): a Discord, Slack or Teams channel, a Telegram chat, LINE users,
    e-mail addresses, a webhook, an ntfy topic or a PagerDuty service. Admins only. `config` holds what is not secret
    (and is shown to admins); `secret` the rest, as one JSON object, encrypted: a webhook URL with its token, a bot
    token, an access token, an SMTP password, a signing secret, header values. Write-only: never returned, logged or
    audited (the API shows its last four characters, or only that it is set)."""

    __tablename__ = "notify_channels"
    __table_args__ = STABLE_IDS

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(64), unique=True)
    kind: Mapped[str] = mapped_column(String(16))           # forgeyard/notify/channels.py: KINDS
    config: Mapped[dict] = mapped_column(JSON, default=dict)
    secret: Mapped[Optional[str]] = mapped_column(EncryptedText("notify_channels.secret"), nullable=True)
    # The event kinds this channel takes (1.6.4 PR 2); NULL: every kind that is on.
    kinds: Mapped[Optional[list]] = mapped_column(JSON, nullable=True)
    language: Mapped[str] = mapped_column(String(8), default="en")     # en | zh-TW
    # Private addresses and plain http allowed: a self-hosted ntfy, a webhook or a mail relay on your network.
    inside_network: Mapped[bool] = mapped_column(Boolean, default=False)
    # A daily quiet window (1.6.4 PR 2), e.g. {"start": "22:00", "end": "07:00"}; NULL: none.
    quiet: Mapped[Optional[dict]] = mapped_column(JSON, nullable=True)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    created_by: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    last_ok_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    last_error_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    last_error: Mapped[Optional[str]] = mapped_column(String(300), nullable=True)   # redacted: no URL path, no token


class NotifyAlert(Base):
    """An alert's state (1.6.4 PR 2, #191), so a restart neither repeats nor loses one: `kind@scope` is pending until
    its wait is over, then firing, then resolved. `facts` are what the messages use: names, counts, times; never a
    secret or a prompt."""

    __tablename__ = "notify_alerts"
    __table_args__ = STABLE_IDS

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    key: Mapped[str] = mapped_column(String(160), unique=True)          # kind@scope, e.g. machine.offline@machine:3
    kind: Mapped[str] = mapped_column(String(48))
    scope: Mapped[str] = mapped_column(String(100))
    severity: Mapped[str] = mapped_column(String(8))                    # error | warning | info
    state: Mapped[str] = mapped_column(String(10))                      # pending | firing | resolved
    facts: Mapped[dict] = mapped_column(JSON, default=dict)
    since_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    fired_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    resolved_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    last_sent_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    flaps: Mapped[int] = mapped_column(Integer, default=0)
    muted_until: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)


class NotifyDelivery(Base):
    """One message to one channel (1.6.4, #191): the outbox and, for 30 days, the log of what was sent. A sender claims
    a due row by moving its `next_at` on with a conditional UPDATE (forgeyard/notify/outbox.py), so two servers never
    send one row twice. `error` is redacted: never a URL's path, a token or a password."""

    __tablename__ = "notify_deliveries"

    id: Mapped[int] = mapped_column(BigInteger().with_variant(Integer, "sqlite"), primary_key=True)
    alert_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)        # NULL: a test message
    channel_id: Mapped[int] = mapped_column(ForeignKey("notify_channels.id", ondelete="CASCADE"))
    event: Mapped[str] = mapped_column(String(10))       # fire | resolve | repeat | digest | test
    status: Mapped[str] = mapped_column(String(8))       # pending | failed (retried) | sent | dropped
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    next_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    sent_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    error: Mapped[Optional[str]] = mapped_column(String(300), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    __table_args__ = (
        Index("ix_notify_deliveries_due", "status", "next_at"),
        Index("ix_notify_deliveries_created", "created_at"),
        Index("ix_notify_deliveries_channel", "channel_id", "id"),
        STABLE_IDS,
    )


class VideoJob(Base):
    """A video being made (1.3, /v1/videos): asked through the gateway, made by one replica, which holds
    the job and its file (vLLM-Omni keeps both on the replica). The gateway relays its status and its
    content from that replica; a replica that is gone or restarted takes its jobs with it, and the job
    then reports `failed` (or, made already, its content is gone). Results expire after the
    deployment's `keep_minutes` and are deleted on the replica; the row goes a week later.

    Who may see it: the API key that asked (source "api", key_id) or, from the Playground, the person
    (source "console", user_id). `public_id` is the opaque id clients use; another key's id answers 404.
    The prompt is not stored."""

    __tablename__ = "video_jobs"
    __table_args__ = (Index("ix_video_jobs_owner", "source", "key_id", "user_id"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    public_id: Mapped[str] = mapped_column(String(40), unique=True)       # video_<32 hex>, random
    source: Mapped[str] = mapped_column(String(8))                        # api | console
    key_id: Mapped[int] = mapped_column(Integer, default=0)               # 0: the console
    user_id: Mapped[int] = mapped_column(Integer, default=0)
    username: Mapped[str] = mapped_column(String(64), default="")
    model: Mapped[str] = mapped_column(String(128))                       # the served name asked for
    deployment_id: Mapped[Optional[int]] = mapped_column(ForeignKey("deployments.id", ondelete="SET NULL"),
                                                         nullable=True, index=True)
    replica_uid: Mapped[str] = mapped_column(String(32))                  # the replica that holds it
    replica_epoch: Mapped[str] = mapped_column(String(32))                # its generation:restarts then
    upstream_id: Mapped[str] = mapped_column(String(128))                 # the engine's own job id
    status: Mapped[str] = mapped_column(String(16), index=True)           # queued | in_progress | completed | failed
    progress: Mapped[int] = mapped_column(Integer, default=0)
    size: Mapped[str] = mapped_column(String(16))                         # WIDTHxHEIGHT asked
    seconds: Mapped[int] = mapped_column(Integer)                         # seconds asked
    frames: Mapped[int] = mapped_column(Integer)                          # frames asked of the engine
    fps: Mapped[int] = mapped_column(Integer)
    duration_ms: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)  # what was made, once made
    gpus: Mapped[int] = mapped_column(Integer, default=1)
    error_code: Mapped[Optional[str]] = mapped_column(String(40), nullable=True)
    error: Mapped[Optional[str]] = mapped_column(String(400), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    started_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    # A job at work past this is stopped and reported failed (the deployment's timeout when asked).
    deadline_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    keep_s: Mapped[int] = mapped_column(Integer)                          # how long a result is kept, when asked
    expires_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True, index=True)
    # Its file is gone from the replica: expired and deleted there, or lost with the replica.
    removed: Mapped[bool] = mapped_column(Boolean, default=False)
    counted: Mapped[bool] = mapped_column(Boolean, default=False)         # its usage is recorded


class ModelDownload(Base):
    """A "Download to…" request (1.4, issue #35): one catalog model (and, by default, the engine of a
    recipe) downloaded into one machine's model cache before anything is deployed there. The agent gets
    it in `desired.downloads` while it is queued or downloading, fetches it with the code a replica uses,
    and reports its progress; it starts nothing.

    Whether a model *is* on a machine is never read from here: that is what its agent reports
    (`nodes.model_cache`). Finished rows (done, failed, cancelled) are history: kept 30 days, at most 20
    per machine."""

    __tablename__ = "model_downloads"
    __table_args__ = STABLE_IDS

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    # What the agent knows it by. Random, like replicas.uid.
    uid: Mapped[str] = mapped_column(String(32), unique=True, default=lambda: uuid.uuid4().hex)
    # NULL (1.5.2, #95, migration 0017): an engine alone, the image or program of `recipe`'s variant for the machine.
    model_id: Mapped[Optional[int]] = mapped_column(ForeignKey("models.id", ondelete="CASCADE"), nullable=True,
                                                    index=True)
    node_id: Mapped[int] = mapped_column(ForeignKey("nodes.id", ondelete="CASCADE"), index=True)
    # The GGUF file of the commit, when the catalog model is one GGUF file (its cache key includes it).
    file: Mapped[Optional[str]] = mapped_column(String(512), nullable=True)
    # Also fetch this recipe's engine (archive or image) for the variant this machine would use. NULL: the
    # model only.
    recipe: Mapped[Optional[str]] = mapped_column(String(40), nullable=True)
    state: Mapped[str] = mapped_column(String(16), default="queued", index=True)  # queued | downloading | done | failed | cancelled
    # How it was fetched, last: direct | server | machine (1.4.1: from `source_node_id`'s cache, through the server).
    via: Mapped[str] = mapped_column(String(16), default="direct")
    source_node_id: Mapped[Optional[int]] = mapped_column(ForeignKey("nodes.id", ondelete="SET NULL"), nullable=True)
    # Progress, the same shape as replicas.download: {phase, done, total, file?, layers?, …}.
    download: Mapped[Optional[dict]] = mapped_column(JSON, nullable=True)
    reason: Mapped[Optional[str]] = mapped_column(String(400), nullable=True)
    requested_by: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    finished_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)

    model: Mapped[Optional[CatalogModel]] = relationship()
    node: Mapped[Node] = relationship(foreign_keys=[node_id])
    source_node: Mapped[Optional[Node]] = relationship(foreign_keys=[source_node_id])


class ImagePin(Base):
    """The recorded ids of an engine copy's image (1.5.2, issue #95): what "Try this version" read from the registry
    for a `repo:tag@sha256:…` it pinned, in the shape of forgeyard/recipes/images.lock.json's entries, so the copy's
    image is relayed through the server, matched after `docker load`, shown on machine pages and removable like a
    built-in's (forgeyard/workloads/images.py entry_for). One row per image, shared by every copy that names it; a
    row no custom recipe names any more is removed. `signature`: what the server verified about it at Try time
    (forgeyard/models/signatures.py): {"status": "verified", "repository", "workflow", …} or {"status": "unsigned",
    …}; agents never verify, they run this digest."""

    __tablename__ = "image_pins"

    ref: Mapped[str] = mapped_column(String(255), primary_key=True)
    entry: Mapped[dict] = mapped_column(JSON)
    signature: Mapped[Optional[dict]] = mapped_column(JSON, nullable=True)
    recorded_by: Mapped[str] = mapped_column(String(64))
    recorded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class EngineTrial(Base):
    """A trial run of an engine (1.5.2, issue #95, PR 4; forgeyard/models/trials.py): a temporary, isolated deployment of
    one catalog model with that engine on one machine, a few checks against its replica, then the deployment is
    removed. Usually of a copy "Try this version" made, compared with its built-in engine. The row is the record: kept
    after the copy, the model or the machine is gone (their names are kept here), for the engine page's history.

    `checks`: [{id, label, value, expected, ok (true | false | null: not checked), note}]; `comparison`: the built-in
    engine's numbers for the same model, when known; `measurements`: what the trial measured while it ran (memory
    readings, start time, latencies). `deployment_id`: the temporary deployment while it exists (never in /v1/models,
    never callable with a key, never counted in usage, sleep or automatic replicas)."""

    __tablename__ = "engine_trials"
    __table_args__ = (Index("ix_engine_trials_recipe", "recipe", "id"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    recipe: Mapped[str] = mapped_column(String(40))                       # the engine tried (a copy, or a built-in)
    builtin: Mapped[Optional[str]] = mapped_column(String(40), nullable=True)   # its built-in engine (based_on)
    engine: Mapped[str] = mapped_column(String(40))                       # vllm, llama.cpp…
    engine_version: Mapped[str] = mapped_column(String(64))
    model_id: Mapped[Optional[int]] = mapped_column(ForeignKey("models.id", ondelete="SET NULL"), nullable=True)
    model_name: Mapped[str] = mapped_column(String(64))
    task: Mapped[str] = mapped_column(String(16))
    node_id: Mapped[Optional[int]] = mapped_column(ForeignKey("nodes.id", ondelete="SET NULL"), nullable=True)
    machine_name: Mapped[str] = mapped_column(String(128))
    gpus: Mapped[list] = mapped_column(JSON, default=list)                # [{key, index, model}] once placed
    params: Mapped[dict] = mapped_column(JSON, default=dict)
    estimate: Mapped[dict] = mapped_column(JSON, default=dict)
    reserved: Mapped[Optional[int]] = mapped_column(BigInteger, nullable=True)   # per GPU, or of RAM
    deployment_id: Mapped[Optional[int]] = mapped_column(ForeignKey("deployments.id", ondelete="SET NULL"),
                                                         nullable=True, index=True)
    requested_by: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    ready_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    deadline_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    state: Mapped[str] = mapped_column(String(16), default="running", index=True)  # running | passed | failed | cancelled
    phase: Mapped[Optional[str]] = mapped_column(String(16), nullable=True)        # starting | measuring | asking
    checks: Mapped[list] = mapped_column(JSON, default=list)
    comparison: Mapped[Optional[dict]] = mapped_column(JSON, nullable=True)
    measurements: Mapped[dict] = mapped_column(JSON, default=dict)
    summary: Mapped[Optional[str]] = mapped_column(String(500), nullable=True)


_engine = None
_SessionLocal = None


def get_engine():
    global _engine, _SessionLocal
    if _engine is None:
        settings = get_settings()
        url = settings.db_url
        kwargs = {}
        # 1.6.5: the data directory 0700 and the SQLite file 0600, made so or tightened (forgeyard/security/datadir.py).
        datadir.secure(settings.data_dir, datadir.sqlite_file(url))
        if url.startswith("sqlite"):
            kwargs["connect_args"] = {"check_same_thread": False}
        _engine = create_engine(url, **kwargs)
        if url.startswith("sqlite"):
            @event.listens_for(_engine, "connect")
            def _sqlite_pragmas(conn, _record):
                cur = conn.cursor()
                cur.execute("PRAGMA foreign_keys=ON")
                cur.execute("PRAGMA journal_mode=WAL")
                cur.execute("PRAGMA busy_timeout=5000")
                cur.close()
        else:
            @event.listens_for(_engine, "connect")
            def _utc_sessions(conn, _record):
                # #554: PostgreSQL hands back times, and works out days in SQL, in the session's time zone, which is
                # the database's default unless the client sets one; a customer's database need not run in UTC. As
                # Django does: set UTC on each new connection when the server reports another zone (PgBouncer keeps
                # TimeZone per client), and commit, or the pool's rollback would undo it.
                if conn.info.parameter_status("TimeZone") != "UTC":
                    with conn.cursor() as cur:
                        cur.execute("SET TIME ZONE 'UTC'")
                    conn.commit()
        _SessionLocal = sessionmaker(bind=_engine, expire_on_commit=False)
    return _engine


def reset_engine() -> None:
    """Forget the engine (tests switch databases between cases)."""
    global _engine, _SessionLocal
    if _engine is not None:
        _engine.dispose()
    _engine = None
    _SessionLocal = None


def get_db() -> Iterator:
    get_engine()
    db = _SessionLocal()
    try:
        yield db
    finally:
        db.close()


def new_session():
    """A database session outside a request (WebSocket handlers, background tasks). Close it."""
    get_engine()
    return _SessionLocal()


def add_to_row(db, model, where: list, deltas: dict, row, also: Optional[dict] = None) -> bool:
    """Add `deltas` ({column: amount}) to the one row of `model` that `where` selects, in the database itself
    (`SET col = coalesce(col, 0) + :amount`), so two writers (two threads, or two servers on one database, #196) never
    lose each other's counts the way loading the row, adding and writing the total back would. `also` ({column: value})
    is set as given. When no row matches, `row` (a new object with the same amounts) is inserted in a savepoint; if another writer inserted the same
    row first (the table's unique index on the row's key refuses ours), the amounts are added to that row instead.
    The caller commits. Returns True when this call inserted the row."""
    from sqlalchemy import update
    from sqlalchemy.exc import IntegrityError

    values = {name: func.coalesce(getattr(model, name), 0) + amount for name, amount in deltas.items()}
    values.update(also or {})
    stmt = update(model).where(*where).values(**values).execution_options(synchronize_session=False)
    if db.execute(stmt).rowcount:
        return False
    try:
        with db.begin_nested():
            db.add(row)
        return True
    except IntegrityError:
        db.execute(stmt)
        return False


def as_utc(value: Optional[datetime]) -> Optional[datetime]:
    """The value in UTC. SQLite returns naive datetimes even for timezone=True columns: treat them as UTC.
    PostgreSQL returns them in the session's time zone, which need not be UTC (#551): convert them."""
    if value is None:
        return value
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)
