"""Changes to an account that the users API and extensions make the same way (1.6.8, #336).

`set_status` is part of the extension interface (forgeyard/extensions.py): a directory sync disables and enables
accounts with it, as an admin does in the users API."""

from __future__ import annotations

from sqlalchemy.orm import Session as DbSession

from forgeyard.db import User
from forgeyard.security import sessions


class OwnerProtected(Exception):
    """The owner's status never changes."""


def set_status(db: DbSession, user: User, status: str) -> dict:
    """Set the account's status ("active", "disabled" or "pending"). Answers the changes made, for the audit log:
    {"status": [before, after]} and, when it disables the account, "sessions_ended" (every session of the account
    ends); {} when the status is already that. Raises OwnerProtected for the owner. The caller commits and audits."""
    if status == user.status:
        return {}
    if user.is_owner:
        raise OwnerProtected("The owner cannot be disabled.")
    changes: dict = {"status": [user.status, status]}
    user.status = status
    if status == "disabled":
        changes["sessions_ended"] = sessions.revoke_all(db, user.id, "account_disabled")
    return changes
