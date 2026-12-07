"""Phase 7.37a: a feed marked as a master source (plan docs/plans/phase-7.37a.md, A16). No model call.

GET  /api/amaze/feeds/{feed_id}/master-source   any backend role: master_source_shown (the version in force, every version).
POST /api/amaze/feeds/{feed_id}/master-source   the backend team: master_source_saved (a new version) or
                                                master_source_unchanged; 409 master_source_exists (names the source feed);
                                                422 for kind without provider or the other way round.
"""

from __future__ import annotations

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from apps.api.deps import backend_team_user, backend_user, get_db_session
from apps.api.transactions import in_transaction, read
from core.domain.master_source import MasterSourceInput
from core.steps.master_source import (
    MasterSourceSaved,
    MasterSourceShown,
    MasterSourceUnchanged,
    master_source_of,
    set_master_source,
)
from ports.identity.base import User

router = APIRouter(prefix="/api/amaze", tags=["master-source"], dependencies=[Depends(backend_user)])
DbSession = Annotated[Session, Depends(get_db_session)]


@router.get("/feeds/{feed_id}/master-source", response_model=MasterSourceShown)
def get_master_source(feed_id: UUID, session: DbSession):
    return read(session, lambda: master_source_of(session, feed_id))


@router.post("/feeds/{feed_id}/master-source", response_model=MasterSourceSaved | MasterSourceUnchanged)
def save_master_source(feed_id: UUID, body: MasterSourceInput, session: DbSession,
                       user: Annotated[User, Depends(backend_team_user)]):
    return in_transaction(session, lambda: set_master_source(session, feed_id=feed_id, kind=body.kind,
                                                             provider=body.provider, user=user))
