"""Setup, sign-in, sign-out, registration, own password and own sessions."""

from __future__ import annotations

import threading
from typing import Optional

from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session as DbSession

from forgeyard import audit
from forgeyard.api import links
from forgeyard.api.tls import tls_state
from forgeyard.api.deps import (
    Caller,
    cookie_secure,
    current,
    fail,
    normalise_username,
    signed_in,
    user_out,
)
from forgeyard.config import get_settings
from forgeyard.db import Session, User, get_db, utcnow
from forgeyard.extensions import registry as extensions
from forgeyard.security import mfa, passwords, secrets_store, sessions, sso
from forgeyard.security.client import client_ip
from forgeyard.security.ratelimit import limiter, retry_after

router = APIRouter(prefix="/api/auth", tags=["auth"])
_setup_lock = threading.Lock()


class SetupIn(BaseModel):
    setup_token: str = Field(max_length=200)
    username: str = Field(max_length=64)
    password: str = Field(max_length=1024)
    email: Optional[str] = Field(default=None, max_length=255)


class LoginIn(BaseModel):
    username: str = Field(max_length=200)
    password: str = Field(max_length=1024)


class LoginCodeIn(BaseModel):
    challenge: str = Field(max_length=200)
    code: str = Field(max_length=64)


class RegisterIn(BaseModel):
    username: str = Field(max_length=64)
    password: str = Field(max_length=1024)
    email: Optional[str] = Field(default=None, max_length=255)


class PasswordChangeIn(BaseModel):
    current_password: str = Field(max_length=1024)
    new_password: str = Field(max_length=1024)


class LinkCheckIn(BaseModel):
    token: str = Field(max_length=200)


class LinkUseIn(BaseModel):
    token: str = Field(max_length=200)
    password: str = Field(max_length=1024)


def has_users(db: DbSession) -> bool:
    return (db.scalar(select(func.count()).select_from(User)) or 0) > 0


def start_session(request: Request, response: Response, db: DbSession, user: User, *, mfa_at=None,
                  auth_method: str = "password", fresh_until=None) -> None:
    token, row = sessions.create(db, user, client_ip(request), request.headers.get("user-agent"))
    row.mfa_at = mfa_at
    row.auth_method = auth_method      # "sso": signed in through the identity provider (forgeyard/api/sso.py)
    row.fresh_until = fresh_until
    user.last_login_at = utcnow()
    response.set_cookie(
        sessions.COOKIE,
        token,
        max_age=get_settings().session_max_days * 86400,
        httponly=True,
        samesite="strict",
        secure=cookie_secure(request),
        path="/",
    )


def _refused_by_extension(db: DbSession, user: Optional[User], method: str, attempt, ip: str, *,
                          name: Optional[str] = None, challenge=None) -> None:
    """1.6.8 (#336): an extension's login check (SSO-only accounts, ...). A refusal is not a failed try: it is
    audited and answered 403 with the extension's code."""
    why = extensions.login_refused(db, user, method)
    if why is None:
        return
    attempt.not_counted()
    if challenge is not None:  # the two-factor step: this sign-in is over
        mfa.finish_challenge(db, challenge)
    audit.record(db, "auth.login_refused", actor=user, actor_name=None if user else name, ip=ip, method=method,
                 code=why[0])
    db.commit()
    raise fail(403, why[0], why[1])


def _check_password(password: str, username: str) -> None:
    problem = passwords.policy_error(password, username)
    if problem:
        raise fail(422, "weak_password", problem)


@router.get("/state")
def state(request: Request, db: DbSession = Depends(get_db)):
    """What the sign-in screens need before anyone is signed in."""
    row, reason = sessions.resolve(db, request.cookies.get(sessions.COOKIE))
    user = row.user if row is not None else None
    ended = None if row is not None or reason == "no_session" else reason
    return {
        "needs_setup": not has_users(db),
        # 1.6.8 (#336): "off" when an extension's login check would refuse self-registration (SSO-only), so the sign-in
        # page does not offer a form that is always refused.
        "registration": "off" if get_settings().registration == "approval"
        and extensions.login_refused(db, None, "register") else get_settings().registration,
        "user": user_out(user, via_sso=row.auth_method == "sso") if row is not None else None,
        # 1.6.0 (#39): how this browser signed in (password | sso), and until when it counts as freshly signed in
        # through the identity provider (stands in for the password where one is asked again).
        "session": {"auth_method": row.auth_method, "fresh_until": row.fresh_until} if row is not None else None,
        # Why this browser's session ended, so the sign-in page can say so.
        "ended": ended,
        # HTTPS or not: admins get a warning while the server speaks plain HTTP.
        "tls": tls_state(request),
        # 1.6.0 (#39): {"name"} of the first enabled identity provider, else None (unchanged for older clients).
        "sso": sso.public_info(db),
        # 1.6.8 (#336): every enabled provider, in order; the sign-in page offers each.
        "sso_providers": sso.public_providers(db),
    }


@router.post("/setup")
def setup(body: SetupIn, request: Request, response: Response, db: DbSession = Depends(get_db)):
    ip = client_ip(request)
    attempt = limiter.begin_attempt("setup", ip, get_settings().login_free_failures, get_settings().login_ip_failures)
    if attempt.wait:
        raise fail(429, "rate_limited", "Too many tries. Wait a moment.", retry_after=retry_after(attempt.wait))
    with _setup_lock:
        if has_users(db):
            attempt.not_counted()
            raise fail(409, "already_set_up", "Forgeyard already has an owner. Sign in instead.")
        if not secrets_store.setup_token_matches(body.setup_token):  # a wrong token: the try stays counted
            audit.record(db, "setup.token_rejected", ip=ip)
            db.commit()
            raise fail(403, "bad_setup_token",
                       "That setup token is not right. It is printed in the server log at startup.")
        attempt.not_counted()  # the token was right
        username = normalise_username(body.username)
        _check_password(body.password, username)
        owner = User(username=username, email=body.email or None, role="admin", status="active", is_owner=True,
                     password_hash=passwords.hash_password(body.password))
        db.add(owner)
        db.flush()
        audit.record(db, "setup.owner_created", actor=owner, target=username, ip=ip)
        start_session(request, response, db, owner)
        db.commit()
        secrets_store.discard_setup_token()
    return {"user": user_out(owner)}


@router.post("/login")
def login(body: LoginIn, request: Request, response: Response, db: DbSession = Depends(get_db)):
    settings = get_settings()
    ip = client_ip(request)
    name = body.username.strip().lower()
    attempt = limiter.begin_login(name, ip, settings.login_free_failures, settings.login_ip_failures)
    if attempt.wait:
        raise fail(429, "rate_limited", "Too many failed sign-ins. Wait before trying again.",
                   retry_after=retry_after(attempt.wait))
    user = db.scalar(select(User).where(User.username == name))
    if not passwords.verify_password(user.password_hash if user else None, body.password):  # stays counted
        audit.record(db, "auth.login_failed", actor_name=name[:64], ip=ip)
        db.commit()
        raise fail(401, "invalid_credentials", "Wrong username or password.")
    two_factor = mfa.has_factor(db, user.id)
    if user.status != "active" or two_factor:
        # The password was right, so this try is no failure; but the account's earlier failures stay. With two-factor
        # they stay until the code is right (1.6.0, #39): wrong codes add to the same back-off as wrong passwords.
        attempt.not_counted()
    if user.status == "pending":
        raise fail(403, "pending_approval", "Your account is waiting for an admin to approve it.")
    if user.status != "active":
        raise fail(403, "account_disabled", "This account is disabled. Ask an admin.")
    if passwords.needs_rehash(user.password_hash):
        user.password_hash = passwords.hash_password(body.password)
    _refused_by_extension(db, user, "password", attempt, ip)
    if two_factor:
        # 1.6.0 (#39): the password was right; a code from the account's authenticator (or a recovery code) is
        # still to come, at POST /api/auth/mfa. No session yet.
        challenge = mfa.new_challenge(db, user)
        db.commit()
        return {"mfa_required": True, "challenge": challenge,
                "expires_in": int(mfa.CHALLENGE_TTL.total_seconds())}
    attempt.succeeded()
    start_session(request, response, db, user)
    audit.record(db, "auth.login", actor=user, ip=ip)
    db.commit()
    return {"user": user_out(user)}


@router.post("/mfa")
def login_code(body: LoginCodeIn, request: Request, response: Response, db: DbSession = Depends(get_db)):
    """The second step of a sign-in with two-factor: the challenge from /login and a code."""
    settings = get_settings()
    ip = client_ip(request)
    row = mfa.find_challenge(db, body.challenge)
    if row is None:
        raise fail(400, "mfa_challenge_expired", "This sign-in took too long or had too many wrong codes. "
                                                 "Sign in again.")
    user = db.get(User, row.user_id)
    attempt = limiter.begin_login(user.username, ip, settings.login_free_failures, settings.login_ip_failures)
    if attempt.wait:
        raise fail(429, "rate_limited", "Too many failed sign-ins. Wait before trying again.",
                   retry_after=retry_after(attempt.wait))
    if user.status != "active":
        attempt.not_counted()
        mfa.finish_challenge(db, row)
        db.commit()
        raise fail(403, "account_disabled", "This account is disabled. Ask an admin.")
    _refused_by_extension(db, user, "code", attempt, ip, challenge=row)
    # Take one of the challenge's tries before the code is checked, and keep it taken whatever the check does.
    if not mfa.take_try(db, row):
        attempt.not_counted()
        db.rollback()
        raise fail(400, "mfa_challenge_expired", "This sign-in took too long or had too many wrong codes. "
                                                 "Sign in again.")
    db.commit()
    how = mfa.check_code(db, user.id, body.code)
    if how is None:  # the try stays counted, here and in the back-off
        left = mfa.tries_left(db, row)
        audit.record(db, "auth.login_failed", actor=user, ip=ip, reason="mfa_code")
        db.commit()
        raise fail(400, "mfa_code_invalid", "That code is not right.", attempts_left=left)
    if not mfa.finish_challenge(db, row):  # another request with this challenge won
        db.rollback()
        attempt.not_counted()
        raise fail(400, "mfa_challenge_expired", "This sign-in took too long or had too many wrong codes. "
                                                 "Sign in again.")
    attempt.succeeded()
    start_session(request, response, db, user, mfa_at=utcnow())
    audit.record(db, "auth.login", actor=user, ip=ip, mfa=how)
    left = None
    if how == "recovery":
        left = mfa.recovery_left(db, user.id)
        audit.record(db, "auth.recovery_code_used", actor=user, ip=ip, left=left)
    db.commit()
    return {"user": user_out(user), "recovery_codes_left": left}


@router.post("/logout")
def logout(request: Request, response: Response, db: DbSession = Depends(get_db)):
    row, _ = sessions.resolve(db, request.cookies.get(sessions.COOKIE))
    if row is not None:
        sessions.revoke(db, row, "signed_out")
        audit.record(db, "auth.logout", actor=row.user, ip=client_ip(request))
        db.commit()
    response.delete_cookie(sessions.COOKIE, path="/", httponly=True, samesite="strict",
                           secure=cookie_secure(request))
    return {"ok": True}


@router.get("/me")
def me(caller: Caller = Depends(signed_in)):  # also while a required two-factor setup is overdue
    return {"user": user_out(caller.user, via_sso=caller.session.auth_method == "sso"), "session": {
        "id": caller.session.public_id,
        "expires_at": caller.session.expires_at,
        "idle_minutes": get_settings().session_idle_minutes,
        "auth_method": caller.session.auth_method,
        "fresh_until": caller.session.fresh_until,
    }}


@router.post("/register")
def register(body: RegisterIn, request: Request, db: DbSession = Depends(get_db)):
    if get_settings().registration != "approval" or not has_users(db):
        raise fail(403, "registration_closed", "Self-registration is off. Ask an admin for an account.")
    username = normalise_username(body.username)
    _check_password(body.password, username)
    ip = client_ip(request)
    attempt = limiter.begin_attempt("register", ip, get_settings().login_free_failures,
                                    get_settings().login_ip_failures)
    if attempt.wait:
        raise fail(429, "rate_limited", "Too many tries. Wait a moment.", retry_after=retry_after(attempt.wait))
    _refused_by_extension(db, None, "register", attempt, ip, name=username)
    if db.scalar(select(User).where(User.username == username)):  # stays counted
        raise fail(409, "username_taken", "That username is taken.")
    attempt.not_counted()
    user = User(username=username, email=body.email or None, role="user", status="pending",
                password_hash=passwords.hash_password(body.password))
    db.add(user)
    db.flush()
    audit.record(db, "user.registered", actor_name=username, target=username, ip=ip)
    db.commit()
    return {"status": "pending"}


@router.post("/password")
def change_password(body: PasswordChangeIn, caller: Caller = Depends(current), db: DbSession = Depends(get_db)):
    user = caller.user  # same DB session as the route (FastAPI caches get_db per request)
    if not passwords.verify_password(user.password_hash, body.current_password):
        # 400, not 401: a wrong current password must not look like an ended session.
        raise fail(400, "wrong_password", "The current password is not right.")
    _check_password(body.new_password, user.username)
    user.password_hash = passwords.hash_password(body.new_password)
    ended = sessions.revoke_all(db, user.id, "password_changed", keep=caller.session.id)
    audit.record(db, "auth.password_changed", actor=user, ip=caller.ip, other_sessions_ended=ended)
    db.commit()
    return {"ok": True, "other_sessions_ended": ended}


@router.get("/sessions")
def my_sessions(caller: Caller = Depends(current), db: DbSession = Depends(get_db)):
    return {"sessions": [
        {
            "id": s.public_id,
            "current": s.id == caller.session.id,
            "created_at": s.created_at,
            "last_seen_at": s.last_seen_at,
            "expires_at": s.expires_at,
            "ip": s.ip,
            "user_agent": s.user_agent,
            "two_factor": s.mfa_at is not None,
        }
        for s in sessions.live_sessions(db, caller.user.id)
    ], "idle_minutes": get_settings().session_idle_minutes, "max_days": get_settings().session_max_days}


@router.delete("/sessions/{public_id}")
def end_session(public_id: str, caller: Caller = Depends(current), db: DbSession = Depends(get_db)):
    row = db.scalar(select(Session).where(Session.public_id == public_id, Session.user_id == caller.user.id))
    if row is None or row.revoked_at is not None:
        raise fail(404, "not_found", "No such session.")
    sessions.revoke(db, row, "signed_out_elsewhere")
    audit.record(db, "auth.session_ended", actor=caller.user, ip=caller.ip, session=public_id)
    db.commit()
    return {"ok": True, "current": row.id == caller.session.id}


@router.post("/sessions/end-others")
def end_other_sessions(caller: Caller = Depends(current), db: DbSession = Depends(get_db)):
    ended = sessions.revoke_all(db, caller.user.id, "signed_out_elsewhere", keep=caller.session.id)
    audit.record(db, "auth.other_sessions_ended", actor=caller.user, ip=caller.ip, count=ended)
    db.commit()
    return {"ended": ended}


@router.post("/password-link/check")
def check_link(body: LinkCheckIn, db: DbSession = Depends(get_db)):
    link = links.find(db, body.token)
    if link is None:
        raise fail(404, "link_invalid", "This link has expired or was already used. Ask an admin for a new one.")
    user = db.get(User, link.user_id)
    return {"username": user.username, "expires_at": link.expires_at}


@router.post("/password-link")
def use_link(body: LinkUseIn, request: Request, db: DbSession = Depends(get_db)):
    ip = client_ip(request)
    attempt = limiter.begin_attempt("link", ip, get_settings().login_free_failures, get_settings().login_ip_failures)
    if attempt.wait:
        raise fail(429, "rate_limited", "Too many tries. Wait a moment.", retry_after=retry_after(attempt.wait))
    link = links.find(db, body.token)
    if link is None:  # stays counted
        raise fail(404, "link_invalid", "This link has expired or was already used. Ask an admin for a new one.")
    attempt.not_counted()  # a right link does not clear this address's earlier wrong ones
    user = db.get(User, link.user_id)
    _check_password(body.password, user.username)
    user.password_hash = passwords.hash_password(body.password)
    link.used_at = utcnow()
    sessions.revoke_all(db, user.id, "password_changed")
    audit.record(db, "auth.password_set_by_link", actor=user, ip=ip)
    db.commit()
    return {"username": user.username}
