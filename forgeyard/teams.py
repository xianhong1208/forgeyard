"""Teams (1.6.1, #190; 1.7.1, #465): who is in which team, and what a team role allows.

A team role is a second layer next to a person's install-wide role (admin or user):

- a **member** is in the team: the team's page lists them and the teams they are in;
- an **operator** (1.7.1) also sees the team's machines and the shared pool (the machines in no team), and deploys,
  stops, starts, changes (the engine version and extra arguments too) and deletes the team's deployments: on the
  team's machines once it has any. An operator of any team also uses the shared pool: deployments without a team;
- a **manager** can do what an operator can, and adds and removes members, makes and revokes the team's API keys and
  sees the team's usage.

Admins do all of that for every team and every machine, and only admins make, rename and delete teams, choose
managers and operators, put machines in teams and set a team's cloud budget. `users.pool_operator` makes someone an
operator of the shared pool without a team (every install-wide operator from before 1.7.1).

An install without teams behaves as before 1.6.1 for admins and shared-pool operators.
"""

from __future__ import annotations

import re
from typing import Optional

from sqlalchemy import select
from sqlalchemy.orm import Session as DbSession

from forgeyard.db import Deployment, Team, TeamMember, User

ROLES = ("member", "operator", "manager")
OPERATES = ("operator", "manager")  # the team roles with an operator's rights
NAME_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{1,63}$")


def role_in(db: DbSession, user: User, team_id: Optional[int]) -> Optional[str]:
    """`member`, `manager` or None (not in the team, or no team)."""
    if team_id is None:
        return None
    return db.scalar(select(TeamMember.role).where(TeamMember.team_id == team_id, TeamMember.user_id == user.id))


def manages(db: DbSession, user: User, team_id: Optional[int]) -> bool:
    """May this person manage the team (its members, keys and usage)? Admins manage every team."""
    if team_id is None:
        return False
    return user.role == "admin" or role_in(db, user, team_id) == "manager"


def managed_ids(db: DbSession, user: User) -> set[int]:
    """The teams this person manages (as a manager; an admin's rights on every team are not listed here)."""
    return set(db.scalars(select(TeamMember.team_id).where(TeamMember.user_id == user.id,
                                                           TeamMember.role == "manager")).all())


def by_name(db: DbSession, name: str) -> Optional[Team]:
    return db.scalar(select(Team).where(Team.name == (name or "").strip().lower()))


def operates(db: DbSession, user: User, team_id: Optional[int]) -> bool:
    """1.7.1 (#465): may this person deploy for this team (None: without a team, on the shared pool)? Admins: always;
    a team: its operators and managers; no team: every operator (of the shared pool, or of any team)."""
    if user.role == "admin":
        return True
    if team_id is None:
        return is_operator(db, user)
    return role_in(db, user, team_id) in OPERATES


def operated_ids(db: DbSession, user: User) -> set[int]:
    """The teams in which this person is an operator or a manager."""
    return set(db.scalars(select(TeamMember.team_id).where(TeamMember.user_id == user.id,
                                                           TeamMember.role.in_(OPERATES))).all())


def is_operator(db: DbSession, user: User) -> bool:
    """An admin, an operator of the shared pool, or an operator (or manager) in a team: deploys somewhere."""
    return user.role == "admin" or bool(user.pool_operator) or bool(operated_ids(db, user))


def can_manage_deployment(db: DbSession, user: User, d: Deployment) -> bool:
    """1.7.1 (#465): admins every deployment; a team's operators and managers the team's; every operator the
    deployments without a team (the shared pool's)."""
    return operates(db, user, d.team_id)


def brief(team: Optional[Team]) -> Optional[dict]:
    return {"id": team.id, "name": team.name, "title": team.title} if team is not None else None
