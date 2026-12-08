"""Teams (phase 7.39, T1; plan docs/plans/phase-7.39.md, assumption 7). Master data, a person's setting, no model call: a
change is a new version of the team (rule 7), the person and the moment are kept. The step flushes; the caller commits.

add_team(...)    team_saved (version 1).
edit_team(...)   team_saved (the next version); TeamNotFound (404) for an unknown team.
list_teams(...)  teams_listed: the latest version of each team.
InvalidTeam (422, outcome invalid_team): a user the Identity port does not know, a contact that does not exist, or a name
another current team has (case-insensitive). The caller's role (backend team) is checked by the API.
"""

from __future__ import annotations

from typing import Literal
from uuid import UUID

from sqlalchemy.orm import Session

from core.domain.contacts import Contact
from core.domain.teams import Team, TeamInput
from core.repositories.contacts import ContactRepository
from core.repositories.errors import RepositoryError
from core.repositories.teams import TeamRepository
from core.steps.errors import StepInputError
from core.steps.result import StepResult
from ports.identity.base import Identity


class InvalidTeam(StepInputError):
    """A team the input cannot refuse by itself. The message names what is wrong."""

    outcome = "invalid_team"


class TeamNotFound(RepositoryError, LookupError):
    """No team has this team_id (404)."""


class TeamSaved(StepResult):
    outcome: Literal["team_saved"] = "team_saved"
    team: Team


class TeamsListed(StepResult):
    outcome: Literal["teams_listed"] = "teams_listed"
    teams: list[Team]
    users: list[str] = []  # who a team may name (set by the API from the Identity port)
    contacts: list[Contact] = []  # the contacts a team may name (their latest versions)


def _check(session: Session, team: TeamInput, identity: Identity, *, team_id: UUID | None) -> None:
    unknown = [u for u in team.users if identity.get_user(u) is None]
    if unknown:
        raise InvalidTeam(f"invalid_team: not a user of the app: {', '.join(unknown)}")
    missing = sorted(str(c) for c in set(team.contacts) - set(ContactRepository(session).current_of(team.contacts)))
    if missing:
        raise InvalidTeam(f"invalid_team: Not a contact: {', '.join(missing)}")
    taken = [t for t in TeamRepository(session).list_current()
             if t.name.lower() == team.name.lower() and t.team_id != team_id]
    if taken:
        raise InvalidTeam(f"invalid_team: {team.name!r} is already a team")


def add_team(session: Session, *, team: TeamInput, user_id: str, identity: Identity) -> TeamSaved:
    _check(session, team, identity, team_id=None)
    return TeamSaved(team=TeamRepository(session).add_version(team=team, decided_by=user_id))


def edit_team(session: Session, *, team_id: UUID, team: TeamInput, user_id: str, identity: Identity) -> TeamSaved:
    teams = TeamRepository(session)
    if teams.current(team_id) is None:
        raise TeamNotFound(f"No team {team_id}")
    _check(session, team, identity, team_id=team_id)
    return TeamSaved(team=teams.add_version(team=team, decided_by=user_id, team_id=team_id))


def list_teams(session: Session) -> TeamsListed:
    return TeamsListed(teams=TeamRepository(session).list_current(), contacts=ContactRepository(session).list_current())
