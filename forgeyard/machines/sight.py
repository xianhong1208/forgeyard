"""Which machines a person sees (1.7.1, issue #465).

Machines belong to teams (`node_teams`, many to many; only admins put them there). Admins see every machine, with
its addresses and network settings. The machines in no team are the shared pool: every operator sees them (operators
of the shared pool, and operators and managers in any team). A team's machines are seen by its operators and managers.
Plain users (and plain members of a team) see no machine. Nobody but admins sees addresses, host names or network
settings.

Every answer that names a machine asks this module. For a machine the caller cannot see, the answers keep their shape
with the machine fields null, and the events and placement reasons of a deployment that may have run on such a machine
are withheld (forgeyard/api/deployments.py). tests/test_team_machines_sight.py walks every /api route as a person who
sees few machines and fails when an answer names one outside their teams; a new route fails it until it is classified.

Placement: a team with machines places its deployments only there; a team with none, and a deployment without a team,
place anywhere (forgeyard/models/scheduler.py).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Iterable, Optional

from sqlalchemy import delete, select
from sqlalchemy.orm import Session as DbSession

from forgeyard.db import Node, NodeTeam, Team, User


@dataclass(frozen=True)
class Sight:
    """What one person sees of the machines. `all`: every machine, with addresses (admins)."""

    all: bool
    ids: frozenset[int] = frozenset()
    # Names, host names and addresses of the machines this person cannot see: taken out of free text (events) that
    # an answer still shows. Filled only for a person who does not see every machine.
    hidden_words: tuple[str, ...] = field(default=())

    def sees(self, node_id: Optional[int]) -> bool:
        return self.all or (node_id is not None and node_id in self.ids)

    @property
    def details(self) -> bool:
        """Addresses, host names and network settings of the machines seen."""
        return self.all

    def scrub(self, text: Optional[str]) -> Optional[str]:
        """The text without the names and addresses of machines this person cannot see ("another machine")."""
        if not text or self.all or not self.hidden_words:
            return text
        return _pattern(self.hidden_words).sub("another machine", text)


    def redact(self, obj):
        """A JSON-shaped answer without the machines this person cannot see: a machine field holding one is null
        (`machine_id`, `node_id`, a `machine` object with its id, a string that is only its name), and free text
        loses their names and every machine address (scrub)."""
        if self.all:
            return obj
        if isinstance(obj, dict):
            out = {}
            for k, v in obj.items():
                if k in ("machine_id", "node_id", "source_node_id") and isinstance(v, int) and not self.sees(v):
                    out[k] = None
                elif k == "machine" and isinstance(v, dict) and isinstance(v.get("id"), int) and not self.sees(v["id"]):
                    out[k] = None
                else:
                    out[k] = self.redact(v)
            return out
        if isinstance(obj, list):
            return [self.redact(v) for v in obj]
        if isinstance(obj, str) and obj:
            if obj in self.hidden_words:
                return None
            return self.scrub(obj)
        return obj


EVERYTHING = Sight(all=True)


def _pattern(words: tuple[str, ...]) -> re.Pattern:
    alts = "|".join(re.escape(w) for w in sorted(set(words), key=len, reverse=True))
    return re.compile(rf"(?<![\w.-])(?:{alts})(?![\w-])")


def sees_all(user: User) -> bool:
    return user.role == "admin"


def of(db: DbSession, user: User) -> Sight:
    from forgeyard import teams as tm

    if sees_all(user):
        return EVERYTHING
    teams = tm.operated_ids(db, user)
    ids = set(db.scalars(select(NodeTeam.node_id).where(NodeTeam.team_id.in_(teams))).all()) if teams else set()
    if teams or user.pool_operator:
        ids |= set(db.scalars(select(Node.id).where(Node.id.not_in(select(NodeTeam.node_id)))).all())
    ids = frozenset(ids)
    words: list[str] = []
    for name, host, ip in db.execute(select(Node.name, Node.hostname, Node.ip).where(Node.id.not_in(ids))
                                     if ids else select(Node.name, Node.hostname, Node.ip)):
        words += [w for w in (name, host, ip) if w and len(w) >= 2]
    # The addresses of the machines seen are not shown either.
    # (A host name that is also the name of a machine seen stays: the name is shown anyway.)
    shown: set[str] = set()
    for name, host, ip in db.execute(select(Node.name, Node.hostname, Node.ip).where(Node.id.in_(ids))) if ids else ():
        shown.add(name)
        words += [w for w in (host, ip) if w and len(w) >= 2]
    return Sight(all=False, ids=ids, hidden_words=tuple(w for w in words if w not in shown))


def team_nodes(db: DbSession, team_id: Optional[int]) -> set[int]:
    """The machines of a team (empty: none, or no team)."""
    if team_id is None:
        return set()
    return set(db.scalars(select(NodeTeam.node_id).where(NodeTeam.team_id == team_id)).all())


def teams_of(db: DbSession, node_ids: Iterable[int]) -> dict[int, list[dict]]:
    """{machine id: [{id, name, title}]} for these machines."""
    ids = list(node_ids)
    out: dict[int, list[dict]] = {i: [] for i in ids}
    if not ids:
        return out
    for node_id, tid, name, title in db.execute(
            select(NodeTeam.node_id, Team.id, Team.name, Team.title).join(Team, Team.id == NodeTeam.team_id)
            .where(NodeTeam.node_id.in_(ids)).order_by(Team.title, Team.name)):
        out[node_id].append({"id": tid, "name": name, "title": title})
    return out


def set_teams(db: DbSession, node: Node, team_ids: set[int], by: str) -> tuple[list[int], list[int]]:
    """Put the machine in exactly these teams. Answers (added, removed) team ids. Does not commit."""
    have = set(db.scalars(select(NodeTeam.team_id).where(NodeTeam.node_id == node.id)).all())
    added, removed = sorted(team_ids - have), sorted(have - team_ids)
    if removed:
        db.execute(delete(NodeTeam).where(NodeTeam.node_id == node.id, NodeTeam.team_id.in_(removed)))
    for tid in added:
        db.add(NodeTeam(node_id=node.id, team_id=tid, added_by=by))
    return added, removed


def in_no_team(db: DbSession) -> list[Node]:
    """Machines (not revoked) that are in no team."""
    grouped = select(NodeTeam.node_id)
    return list(db.scalars(select(Node).where(Node.id.not_in(grouped), Node.revoked_at.is_(None))
                           .order_by(Node.name)).all())


def for_caller(db: DbSession, caller) -> Sight:
    """The caller's sight, worked out once per request."""
    found = getattr(caller, "_sight", None)
    if found is None:
        found = of(db, caller.user)
        caller._sight = found
    return found


def open_workload(view: Sight, w) -> bool:
    """1.7.1 (#465): may this person read the events and placement reasons of this workload? Only when every machine
    its replicas are on, and the one it is pinned to, is one they see. (What they show is scrubbed too: an event from
    before names a machine it left.)"""
    if view.all:
        return True
    pinned = (w.spec or {}).get("machine_id")
    return (pinned is None or view.sees(pinned)) and all(r.node_id is None or view.sees(r.node_id) for r in w.replicas)
