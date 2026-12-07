"""Phase 7.31b, T3: a feed's stakeholders (plan docs/plans/phase-7.31b.md, assumptions 15 to 17). No model call.

GET  /api/amaze/feeds/{feed_id}/stakeholders   any backend role: stakeholders_shown (the version in force, every version, the
                                               onboarding summaries sent) or stakeholders_not_set; with the app's users.
POST /api/amaze/feeds/{feed_id}/stakeholders   the backend team: stakeholders_saved (a new version); 422 unknown_user or
                                               unknown_contact.
"""

from __future__ import annotations

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from apps.api.deps import backend_team_user, backend_user, get_db_session, get_identity_port
from apps.api.transactions import in_transaction, read
from core.steps.stakeholders import StakeholdersInput, StakeholdersResult, StakeholdersSaved, set_stakeholders, stakeholders_of
from ports.identity import Identity
from ports.identity.base import User

router = APIRouter(prefix="/api/amaze", tags=["stakeholders"], dependencies=[Depends(backend_user)])
DbSession = Annotated[Session, Depends(get_db_session)]
IdentityPort = Annotated[Identity, Depends(get_identity_port)]


@router.get("/feeds/{feed_id}/stakeholders", response_model=StakeholdersResult)
def get_stakeholders(feed_id: UUID, session: DbSession, identity: IdentityPort):
    shown = read(session, lambda: stakeholders_of(session, feed_id))
    return shown.model_copy(update={"users": [u.id for u in identity.list_users()]})


@router.post("/feeds/{feed_id}/stakeholders", response_model=StakeholdersSaved)
def save_stakeholders(feed_id: UUID, body: StakeholdersInput, session: DbSession, identity: IdentityPort,
                      user: Annotated[User, Depends(backend_team_user)]):
    return in_transaction(session, lambda: set_stakeholders(session, feed_id=feed_id, users=body.users,
                                                            contacts=body.contacts, user=user, identity=identity))
