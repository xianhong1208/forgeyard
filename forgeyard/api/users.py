"""User administration (admins only)."""

from __future__ import annotations

from typing import Literal, Optional

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field
from sqlalchemy import select, update
from sqlalchemy.orm import Session as DbSession

from forgeyard import accounts, audit
from forgeyard.api import links
from forgeyard.api.deps import Caller, fail, normalise_username, public_base, require_admin, user_out
from forgeyard.db import NotifyAlert, User, UserIdentity, get_db
from forgeyard.extensions import registry as extensions
from forgeyard.security import mfa, mfa_policy, sessions

router = APIRouter(prefix="/api/users", tags=["users"])

# 1.7.1 (#465): install-wide roles; operator is a team role (forgeyard/teams.py).
Role = Literal["admin", "user"]
Status = Literal["active", "disabled"]


class UserCreateIn(BaseModel):
    username: str = Field(max_length=64)
    email: Optional[str] = Field(default=None, max_length=255)
    role: Role = "user"


class MfaPolicyIn(BaseModel):
    mfa_required: Literal["off", "admins", "everyone"]
    mfa_grace_days: int = Field(default=mfa_policy.DEFAULT_GRACE_DAYS, ge=0, le=mfa_policy.MAX_GRACE_DAYS)


class UserPatchIn(BaseModel):
    role: Optional[Role] = None
    # 1.7.1 (#465): an operator of the shared pool (the machines in no team) without a team role.
    pool_operator: Optional[bool] = None
    status: Optional[Status] = None
    email: Optional[str] = Field(default=None, max_length=255)


def _get(db: DbSession, user_id: int) -> User:
    user = db.get(User, user_id)
    if user is None:
        raise fail(404, "not_found", "No such user.")
    return user


def _not_managed(db: DbSession, user: User, what: str) -> None:
    """1.6.8 (#336): an account an extension's directory manages is changed there, not here."""
    source = extensions.managed_by(db, user)
    if source:
        raise fail(409, "managed_by_directory", f"{user.username} is managed by {source}: {what} there.",
                   managed_by=source)


@router.get("")
def list_users(_: Caller = Depends(require_admin), db: DbSession = Depends(get_db)):
    users = db.scalars(select(User).order_by(User.status != "pending", User.username)).all()
    with_mfa = mfa.users_with_factor(db)
    policy = mfa_policy.load(db)
    linked = set(db.scalars(select(UserIdentity.user_id).distinct()).all())
    return {"users": [user_out(u, has_mfa=u.id in with_mfa, policy=policy, sso_linked=u.id in linked) for u in users]}


def _policy_out(db: DbSession) -> dict:
    """The setting, and how many active people it covers who still have no authenticator."""
    policy = mfa_policy.load(db)
    with_mfa = mfa.users_with_factor(db)
    waiting = due = 0
    for u in db.scalars(select(User).where(User.status == "active")).all():
        e = mfa_policy.enrolment(db, u, policy=policy, has_factor=u.id in with_mfa)
        if e:
            due += e["due"]
            waiting += not e["due"]
    return {**policy.out(), "max_grace_days": mfa_policy.MAX_GRACE_DAYS, "in_grace_period": waiting,
            "setup_overdue": due}


@router.get("/mfa-policy")
def get_mfa_policy(_: Caller = Depends(require_admin), db: DbSession = Depends(get_db)):
    """1.6.0 (#39): whether two-factor sign-in is required, of whom, and the grace period."""
    return _policy_out(db)


@router.put("/mfa-policy")
def set_mfa_policy(body: MfaPolicyIn, caller: Caller = Depends(require_admin), db: DbSession = Depends(get_db)):
    before, after = mfa_policy.save(db, body.mfa_required, body.mfa_grace_days, caller.user.username)
    if (before.level, before.grace_days) != (after.level, after.grace_days):
        audit.record(db, "mfa_policy.changed", actor=caller.user, ip=caller.ip,
                     before={"mfa_required": before.level, "mfa_grace_days": before.grace_days},
                     after={"mfa_required": after.level, "mfa_grace_days": after.grace_days})
    db.commit()
    return _policy_out(db)


@router.post("", status_code=201)
def create_user(body: UserCreateIn, request: Request, caller: Caller = Depends(require_admin),
                db: DbSession = Depends(get_db)):
    username = normalise_username(body.username)
    if db.scalar(select(User).where(User.username == username)):
        raise fail(409, "username_taken", "That username is taken.")
    user = User(username=username, email=body.email or None, role=body.role, status="active")
    db.add(user)
    db.flush()
    token = links.issue(db, user, links.NEW_ACCOUNT_TTL)
    audit.record(db, "user.created", actor=caller.user, target=username, ip=caller.ip, role=body.role)
    db.commit()
    return {"user": user_out(user), "set_password_url": links.url(public_base(request), token),
            "expires_hours": int(links.NEW_ACCOUNT_TTL.total_seconds() // 3600)}


@router.patch("/{user_id}")
def update_user(user_id: int, body: UserPatchIn, caller: Caller = Depends(require_admin),
                db: DbSession = Depends(get_db)):
    user = _get(db, user_id)
    if body.email is not None and (body.email or None) != user.email:
        _not_managed(db, user, "change the e-mail address")
    changes: dict = {}
    if body.role is not None and body.role != user.role:
        if user.is_owner:
            raise fail(409, "owner_protected", "The owner is always an admin.")
        changes["role"] = [user.role, body.role]
        user.role = body.role
    if body.pool_operator is not None and body.pool_operator != bool(user.pool_operator):
        changes["pool_operator"] = [bool(user.pool_operator), body.pool_operator]
        user.pool_operator = body.pool_operator
    if body.status is not None and body.status != user.status:
        if user.id == caller.user.id and not user.is_owner:  # the owner gets owner_protected, below
            raise fail(409, "self_protected", "You cannot disable your own account.")
        approving = user.status == "pending" and body.status == "active"
        try:
            changes.update(accounts.set_status(db, user, body.status))
        except accounts.OwnerProtected as e:
            raise fail(409, "owner_protected", str(e)) from None
        if approving:
            audit.record(db, "user.approved", actor=caller.user, target=user.username, ip=caller.ip)
    if body.email is not None and (body.email or None) != user.email:
        changes["email"] = True
        user.email = body.email or None
    if changes:
        audit.record(db, "user.updated", actor=caller.user, target=user.username, ip=caller.ip, **changes)
    db.commit()
    return {"user": user_out(user)}


@router.delete("/{user_id}")
def delete_user(user_id: int, caller: Caller = Depends(require_admin), db: DbSession = Depends(get_db)):
    user = _get(db, user_id)
    if user.is_owner:
        raise fail(409, "owner_protected", "The owner cannot be deleted.")
    if user.id == caller.user.id:
        raise fail(409, "self_protected", "You cannot delete your own account.")
    _not_managed(db, user, "remove the account")
    name = user.username
    # 1.8.2 (#479): their acknowledgements stay, by nobody (the column refers to the account).
    db.execute(update(NotifyAlert).where(NotifyAlert.acked_by == user.id).values(acked_by=None)
               .execution_options(synchronize_session=False))
    db.delete(user)
    audit.record(db, "user.deleted", actor=caller.user, target=name, ip=caller.ip)
    db.commit()
    return {"ok": True}


@router.post("/{user_id}/password-link")
def reset_link(user_id: int, request: Request, caller: Caller = Depends(require_admin),
               db: DbSession = Depends(get_db)):
    user = _get(db, user_id)
    if user.is_owner and user.id != caller.user.id:
        # A link sets the password and ends every session: from another admin, that would take the owner's account,
        # which no other change here allows (1.6.5). The owner's way back in is `forgeyard users password-link`.
        raise fail(409, "owner_protected", "Only the owner can get a set-password link for the owner.")
    if user.status == "pending":
        raise fail(409, "pending", "Approve the account first.")
    token = links.issue(db, user, links.RESET_TTL)
    audit.record(db, "user.password_link_issued", actor=caller.user, target=user.username, ip=caller.ip)
    db.commit()
    return {"set_password_url": links.url(public_base(request), token),
            "expires_hours": int(links.RESET_TTL.total_seconds() // 3600)}


@router.post("/{user_id}/sign-out")
def force_sign_out(user_id: int, caller: Caller = Depends(require_admin), db: DbSession = Depends(get_db)):
    user = _get(db, user_id)
    ended = sessions.revoke_all(db, user.id, "signed_out_by_admin")
    audit.record(db, "user.signed_out", actor=caller.user, target=user.username, ip=caller.ip, count=ended)
    db.commit()
    return {"ended": ended}


@router.post("/{user_id}/mfa-reset")
def reset_two_factor(user_id: int, caller: Caller = Depends(require_admin), db: DbSession = Depends(get_db)):
    """For someone who lost their authenticator and their recovery codes: remove every factor and recovery code, and
    end their sessions. They sign in with their password alone and can add an authenticator again. The owner's
    factors are the owner's to change, in My account; nobody resets their own here (that would skip the password or
    code My account asks for)."""
    user = _get(db, user_id)
    if user.id == caller.user.id:
        raise fail(409, "self_protected", "Change your own two-factor sign-in in My account.")
    if user.is_owner:
        raise fail(409, "owner_protected", "Only the owner can change the owner's two-factor sign-in.")
    removed = mfa.remove_all(db, user.id)
    if not removed:
        raise fail(409, "mfa_not_enabled", f"{user.username} has no two-factor sign-in to reset.")
    ended = sessions.revoke_all(db, user.id, "mfa_reset")
    audit.record(db, "user.mfa_reset", actor=caller.user, target=user.username, ip=caller.ip, factors=removed,
                 sessions_ended=ended)
    db.commit()
    return {"factors_removed": removed, "sessions_ended": ended, "user": user_out(user, has_mfa=False)}
