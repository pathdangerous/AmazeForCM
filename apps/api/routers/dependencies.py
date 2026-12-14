"""Phase 7.32a: a feed's dependencies (plan docs/plans/phase-7.32a.md). No model call.

GET  /api/amaze/feeds/{feed_id}/load-dependencies   any backend role: dependencies_shown (the version in force, every version,
                                                    the feeds that depend on this one, the open wait, the feeds to choose from).
POST /api/amaze/feeds/{feed_id}/load-dependencies   the backend team: dependencies_saved (a new version); 422 dependency_cycle,
                                                    not_registered or self_dependency, in words.
POST /api/amaze/feeds/{feed_id}/load-successors     phase 7.40, T4: the backend team: successors_saved (Runs before: a new
                                                    version of each feed added or removed); the same 422 refusals, nothing
                                                    written. The GET above now carries the chain for the business date now.

Phase 7.41: the POST takes depends_on_jobs (external jobs; absent keeps the current ones; 422 job_not_found), and the GET
carries `jobs` and `job_choices` (each job's owner team and its report for the feed's business date now).

Not /dependencies: phase 7.23 already answers GET /feeds/{feed_id}/dependencies (what depends on the feed, for the impact).
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from apps.api.deps import backend_team_user, backend_user, get_db_session
from apps.api.transactions import in_transaction, read
from core.domain.dependencies import DependenciesInput, SuccessorsInput
from core.steps.dependencies import (DependenciesSaved, DependenciesShown, SuccessorsSaved, dependencies_of, set_dependencies,
                                     set_successors)
from ports.identity.base import User

router = APIRouter(prefix="/api/amaze", tags=["dependencies"], dependencies=[Depends(backend_user)])
DbSession = Annotated[Session, Depends(get_db_session)]


@router.get("/feeds/{feed_id}/load-dependencies", response_model=DependenciesShown)
def get_dependencies(feed_id: UUID, session: DbSession):
    return read(session, lambda: dependencies_of(session, feed_id, now=datetime.now(UTC)))


@router.post("/feeds/{feed_id}/load-dependencies", response_model=DependenciesSaved)
def save_dependencies(feed_id: UUID, body: DependenciesInput, session: DbSession,
                      user: Annotated[User, Depends(backend_team_user)]):
    return in_transaction(session, lambda: set_dependencies(session, feed_id=feed_id, depends_on=body.depends_on, user=user,
                                                            depends_on_jobs=body.depends_on_jobs))  # 7.41: None keeps them


@router.post("/feeds/{feed_id}/load-successors", response_model=SuccessorsSaved)
def save_successors(feed_id: UUID, body: SuccessorsInput, session: DbSession,
                    user: Annotated[User, Depends(backend_team_user)]):
    return in_transaction(session, lambda: set_successors(session, feed_id=feed_id, runs_before=body.runs_before, user=user))
