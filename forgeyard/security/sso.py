"""Single sign-on (1.6.0, #39, PR 3): the half-done sign-ins and what a provider's ID token means for accounts.

Half-done sign-ins. `POST /api/auth/sso/start` makes a `state`, a PKCE verifier and a nonce. Since 1.8.0 (#196: several
servers behind one load balancer, where the provider's callback may reach another server than the start) none of
it is kept on the server:
- the state is signed: `s1.<random>.<issued at>.<mac>`, an HMAC-SHA256 with a key derived from the server's secret
  key (security/crypto.py, Box.derive), so any server with that key knows a state it or another server issued, and
  for how long it is good (PENDING_SECONDS);
- the rest (verifier, nonce, provider, redirect URI, who started a link or re-authentication, the page to return to,
  the state's sha256) is in the browser's own cookie, encrypted and authenticated with the secret key (AES-256-GCM,
  bound to its purpose): HttpOnly, SameSite=Strict, only for /api/auth/sso, for PENDING_SECONDS. `finish` must come
  with it, so a sign-in someone else started (a link with their code and state) cannot sign this browser in as them,
  and a browser cannot change what it holds.
A state is used once on each server (`used`, kept in memory until it expires; the answer to `finish` also deletes
the cookie). Another server would take it once more within PENDING_SECONDS only with the browser's HttpOnly cookie
and a code the provider has not taken yet: an authorization code is good for one exchange (RFC 6749, 4.1.2), so a
replayed callback fails there. Before 1.8.0 the half-done sign-in was kept in one server's memory: a sign-in started
before the upgrade fails ("took too long"), and the person starts again.

Why the provider's redirect does not finish the sign-in itself: the session cookie is SameSite=Strict, and the
redirect back from the provider is a cross-site navigation, so a cookie set or read during it is not used. The
provider sends the browser to the web UI's page /sso/callback, which POSTs code and state to
/api/auth/sso/finish from our own origin; the session cookie is set on that answer.

Accounts. A provider's account is found by (issuer, subject), never by e-mail (nOAuth, 2023: an e-mail address is
whatever the provider's user typed). Someone the server does not know yet gets an account as the provider says
(`approve`: pending until an admin approves; `automatic`: active, only for an allowed e-mail domain). An existing
account is linked only by its owner, signed in, in My account.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import re
import secrets
import threading
import time
from collections import OrderedDict
from dataclasses import asdict, dataclass
from typing import Optional

from sqlalchemy import select
from sqlalchemy.orm import Session as DbSession

from forgeyard.db import IdentityProvider, User, UserIdentity

PENDING_SECONDS = 600
MAX_USED = 10_000            # states remembered as used on this server; the oldest go first
CLOCK_SKEW = 5               # seconds a state's issue time may be ahead of this server's clock (another server)
STATE_PREFIX = "s1."
STATE_PURPOSE = "sso-state/1"     # the state's HMAC key (crypto.derive)
PENDING_PURPOSE = "sso.pending"   # the cookie's associated data (crypto.seal)
BROWSER_COOKIE = "forgeyard_sso"
COOKIE_PATH = "/api/auth/sso"
PURPOSES = ("login", "link", "reauth")
NEW_ACCOUNTS = ("approve", "automatic")
ROLES = ("admin", "operator", "user")
RANK = {"user": 0, "operator": 1, "admin": 2}
DEFAULT_SCOPES = "openid email profile"


def digest(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


@dataclass
class Pending:
    purpose: str                    # login | link | reauth
    provider_id: int
    verifier: str
    nonce: str
    redirect_uri: str
    user_id: Optional[int] = None   # link and reauth: who started it
    provider_key: tuple = ()        # (issuer, client id): the provider changed in between, the sign-in cannot finish
    next: str = "/"


def _state_mac(body: str) -> str:
    from forgeyard.security import crypto

    return base64.urlsafe_b64encode(hmac.new(crypto.derive(STATE_PURPOSE), body.encode(), hashlib.sha256)
                                    .digest()).rstrip(b"=").decode()


def new_state(now: Optional[float] = None) -> str:
    body = f"{STATE_PREFIX}{secrets.token_urlsafe(32)}.{int(time.time() if now is None else now)}"
    return f"{body}.{_state_mac(body)}"


class UsedStates:
    def __init__(self):
        self._lock = threading.Lock()
        self._items: "OrderedDict[str, int]" = OrderedDict()   # sha256(state) -> issued at

    def take(self, state: Optional[str], now: Optional[float] = None) -> bool:
        """True once (on this server) for a state a server with this secret key issued less than PENDING_SECONDS
        ago; False for anything else: made up, changed, too old or used."""
        body, dot, mac = (state or "").rpartition(".")
        if not dot or not body.startswith(STATE_PREFIX) or not hmac.compare_digest(mac.encode(),
                                                                                   _state_mac(body).encode()):
            return False
        issued = body.rpartition(".")[2]
        now = time.time() if now is None else now
        if not issued.isdigit() or not (int(issued) - CLOCK_SKEW <= now < int(issued) + PENDING_SECONDS):
            return False
        key = digest(state)
        with self._lock:
            while self._items:
                first, at = next(iter(self._items.items()))
                if now < at + PENDING_SECONDS and len(self._items) < MAX_USED:
                    break
                del self._items[first]
            if key in self._items:
                return False
            self._items[key] = int(issued)
        return True

    def reset(self) -> None:
        with self._lock:
            self._items.clear()


used = UsedStates()


def take(state: Optional[str]) -> bool:
    """The state of a finish: genuine, not too old, and now used (UsedStates.take)."""
    return used.take(state)


def seal_pending(state: str, item: Pending) -> str:
    """The browser cookie's value for a sign-in that has `state`."""
    from forgeyard.security import crypto

    return crypto.seal(json.dumps({**asdict(item), "state": digest(state)}, separators=(",", ":")), PENDING_PURPOSE)


def open_pending(cookie: Optional[str], state: str) -> Optional[Pending]:
    """What the browser's cookie holds for the sign-in that has `state`; None when it has no cookie, or one this
    server's key did not seal, or one for another sign-in."""
    from forgeyard.security import crypto

    if not cookie:
        return None
    try:
        data = json.loads(crypto.unseal(cookie, PENDING_PURPOSE))
        if not hmac.compare_digest(str(data.pop("state")).encode(), digest(state).encode()):
            return None
        data["provider_key"] = tuple(data.get("provider_key") or ())
        return Pending(**data)
    except (crypto.SecretError, ValueError, TypeError, KeyError, AttributeError):
        return None


def reset() -> None:
    used.reset()


def new_secret() -> str:
    return secrets.token_urlsafe(32)


def new_verifier() -> str:
    return secrets.token_urlsafe(64)  # 86 characters (RFC 7636: 43 to 128)


# ------------------------------------------------------------------ the providers
# 1.6.8 (#336): every read path takes a provider by its id. The community edition keeps one provider (the admin API's
# limit, extensions.identity_provider_limit); an extension may allow more.
def providers(db: DbSession) -> list[IdentityProvider]:
    return list(db.scalars(select(IdentityProvider).order_by(IdentityProvider.id)))


def provider(db: DbSession) -> Optional[IdentityProvider]:
    """The first provider: what the single-provider admin API (`/api/identity-provider` without an id) works on."""
    return db.scalar(select(IdentityProvider).order_by(IdentityProvider.id).limit(1))


def enabled_providers(db: DbSession) -> list[IdentityProvider]:
    return [p for p in providers(db) if p.enabled]


def enabled_provider(db: DbSession, provider_id: Optional[int] = None) -> Optional[IdentityProvider]:
    """The enabled provider with this id; without an id, the only enabled one (None when there are several)."""
    if provider_id is not None:
        p = db.get(IdentityProvider, provider_id)
        return p if p is not None and p.enabled else None
    on = enabled_providers(db)
    return on[0] if len(on) == 1 else None


def public_providers(db: DbSession) -> list[dict]:
    """What the sign-in page needs: each enabled provider's id and name (none without the server's extra packages)."""
    from forgeyard.security import oidc

    return [{"id": p.id, "name": p.name} for p in enabled_providers(db)] if oidc.available() else []


def public_info(db: DbSession) -> Optional[dict]:
    """The first enabled provider's name, or None: the sign-in state's `sso`, unchanged for older clients."""
    listed = public_providers(db)
    return {"name": listed[0]["name"]} if listed else None


def normalise_domains(raw: list[str]) -> list[str]:
    out: list[str] = []
    for d in raw:
        d = d.strip().lower().lstrip("@").rstrip(".")
        if d and d not in out:
            out.append(d)
    return out


def domain_problem(domain: str) -> Optional[str]:
    if not re.fullmatch(r"(?=.{1,253}$)([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z][a-z0-9-]{0,62}", domain):
        return f"{domain!r} is not a domain name (example.com)"
    return None


def scopes_of(raw: str) -> str:
    """Space-separated scopes, `openid` always first and once."""
    words = [w for w in raw.split() if w]
    return " ".join(["openid", *[w for w in dict.fromkeys(words) if w != "openid"]])


# ------------------------------------------------------------------ claims
def email_of(claims: dict) -> Optional[str]:
    email = claims.get("email")
    return email.strip()[:255] if isinstance(email, str) and "@" in email else None


def domain_allowed(p: IdentityProvider, claims: dict) -> Optional[str]:
    """None when an account may be made for these claims, else why not: `domain_not_allowed` (the list is set and
    the address is not in it, or there is no address) or `email_unverified` (the provider says it did not check it)."""
    domains = p.allowed_domains or []
    if not domains:
        return None
    email = email_of(claims)
    if email is None or email.rsplit("@", 1)[1].lower() not in domains:
        return "domain_not_allowed"
    if claims.get("email_verified") is False or claims.get("email_verified") == "false":
        return "email_unverified"
    return None


def mapped_role(p: IdentityProvider, claims: dict) -> Optional[str]:
    """The role the claim gives: the highest one any of its values maps to, `user` when none maps; None (leave the
    role alone) when no mapping is set or the token does not carry the claim at all."""
    if not p.role_claim or not p.role_mapping:
        return None
    if p.role_claim not in claims:
        return None
    value = claims[p.role_claim]
    values = [value] if isinstance(value, str) else [v for v in value if isinstance(v, str)] \
        if isinstance(value, list) else []
    roles = [p.role_mapping[v] for v in values if p.role_mapping.get(v) in ROLES]
    return max(roles, key=RANK.__getitem__) if roles else "user"


def apply_role(user: User, role: Optional[str]) -> Optional[list[str]]:
    """Set the role from the provider; the owner's is never changed. Returns [before, after] when it changed.
    1.7.1 (#465): `operator` is a team role now: a provider's `operator` makes the person an operator of the shared
    pool (a user with pool_operator), as an install-wide operator became on the upgrade."""
    current = "admin" if user.role == "admin" else "operator" if user.pool_operator else "user"
    if role is None or user.is_owner or current == role:
        return None
    user.role, user.pool_operator = ("admin" if role == "admin" else "user"), role == "operator"
    return [current, role]


_NAME_BAD = re.compile(r"[^a-z0-9._-]+")


def username_for(db: DbSession, claims: dict) -> str:
    """A free username from the provider's preferred_username or the e-mail's local part (lower case, [a-z0-9._-],
    2 to 64 characters), with -2, -3, … when it is taken."""
    raw = claims.get("preferred_username")
    if not isinstance(raw, str) or not raw.strip():
        email = email_of(claims)
        raw = email.split("@", 1)[0] if email else "sso-user"
    base = _NAME_BAD.sub("-", raw.strip().lower().split("@", 1)[0]).strip("._-")[:60] or "sso-user"
    if len(base) < 2:
        base = f"{base}-user"
    name, n = base, 1
    while db.scalar(select(User.id).where(User.username == name)) is not None:
        n += 1
        name = f"{base[:60 - len(str(n))]}-{n}"
    return name


def identity_for(db: DbSession, issuer: str, subject: str) -> Optional[UserIdentity]:
    return db.scalar(select(UserIdentity).where(UserIdentity.issuer == issuer, UserIdentity.subject == subject))


def identities_of(db: DbSession, user_id: int) -> list[UserIdentity]:
    return list(db.scalars(select(UserIdentity).where(UserIdentity.user_id == user_id).order_by(UserIdentity.id)))
