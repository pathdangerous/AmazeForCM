"""Phase 7.39, T1: teams (plan docs/plans/phase-7.39.md, assumption 7). No model call.

GET  /api/amaze/teams             any backend role: teams_listed (the latest version of each), the app's users and the contacts.
POST /api/amaze/teams             the backend team: team_saved (version 1); 422 for a bad email, no member or invalid_team.
POST /api/amaze/teams/{team_id}   the backend team: team_saved (the next version); 404 team_not_found.
"""

from __future__ import annotations

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from apps.api.deps import backend_team_user, backend_user, get_db_session, get_identity_port
from apps.api.transactions import in_transaction, read
from core.domain.teams import TeamInput
from core.steps.teams import TeamSaved, TeamsListed, add_team, edit_team, list_teams
from ports.identity import Identity
from ports.identity.base import User

router = APIRouter(prefix="/api/amaze", tags=["teams"], dependencies=[Depends(backend_user)])
DbSession = Annotated[Session, Depends(get_db_session)]
IdentityPort = Annotated[Identity, Depends(get_identity_port)]


@router.get("/teams", response_model=TeamsListed)
def get_teams(session: DbSession, identity: IdentityPort):
    listed = read(session, lambda: list_teams(session))
    return listed.model_copy(update={"users": [u.id for u in identity.list_users()]})


@router.post("/teams", response_model=TeamSaved)
def post_team(body: TeamInput, session: DbSession, identity: IdentityPort, user: Annotated[User, Depends(backend_team_user)]):
    return in_transaction(session, lambda: add_team(session, team=body, user_id=user.id, identity=identity))


@router.post("/teams/{team_id}", response_model=TeamSaved)
def post_team_version(team_id: UUID, body: TeamInput, session: DbSession, identity: IdentityPort,
                      user: Annotated[User, Depends(backend_team_user)]):
    return in_transaction(session, lambda: edit_team(session, team_id=team_id, team=body, user_id=user.id, identity=identity))
