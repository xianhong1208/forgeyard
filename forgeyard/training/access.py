"""Who sees and acts on training datasets and jobs (1.8.1, #41).

Training is an operator's action, like a deploy (forgeyard/teams.py): a dataset or a job belongs to a team, or to the
person who made it when it names none.

- Making one for a team: admins and the team's operators and managers (`teams.operates`). A team the caller is not in
  answers 404 `team_not_found`, as for a deploy. Without a team: admins and every operator (`can_run_workloads`).
- Seeing, cancelling and deleting: admins every one; a team's operators and managers the team's; the person who made
  one without a team. Anyone else gets 404, as if it did not exist (as someone else's API key).
"""

from __future__ import annotations

from typing import Optional

from sqlalchemy import or_
from sqlalchemy.orm import Session as DbSession

from forgeyard import teams as tm
from forgeyard.api.deps import Caller, can_run_workloads, fail
from forgeyard.db import Team, User


def team_for_new(db: DbSession, caller: Caller, name: Optional[str]) -> Optional[Team]:
    """The team a new dataset or job names (None: the caller's own), after checking the caller may make it."""
    user = caller.user
    if name is None or not name.strip():
        if not can_run_workloads(user):
            raise fail(403, "forbidden", "Only admins and operators train models.")
        return None
    team = tm.by_name(db, name)
    if team is None or (user.role != "admin" and tm.role_in(db, user, team.id) is None):
        raise fail(404, "team_not_found", f"No team named {name.strip()}.")
    if not tm.operates(db, user, team.id):
        raise fail(403, "not_team_operator", "Only admins and the team's operators train models for it.")
    return team


def sees(db: DbSession, user: User, team_id: Optional[int], user_id: Optional[int]) -> bool:
    if user.role == "admin":
        return True
    if team_id is not None:
        return tm.operates(db, user, team_id)
    return user_id == user.id


def visible(db: DbSession, user: User, model):
    """A where clause: the rows of `model` (Dataset or TrainingJob) this person sees; None: every row (admins)."""
    if user.role == "admin":
        return None
    mine = (model.team_id.is_(None)) & (model.user_id == user.id)
    teams = tm.operated_ids(db, user)
    return or_(mine, model.team_id.in_(teams)) if teams else mine
