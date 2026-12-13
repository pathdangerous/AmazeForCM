"""Phase 7.40: a load's run timeline and a feed's run benchmarks (plan docs/plans/phase-7.40.md). Read only, any backend
role, no model call.

GET /api/amaze/loads/{load_id}/timeline   timeline_shown (T1); 404 for an unknown load.
GET /api/amaze/feeds/{feed_id}/runs       runs_shown (T2): the last 30 scheduled loads' times and figures; 404 for an
                                          unknown feed.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from apps.api.deps import backend_user, get_db_session
from apps.api.transactions import read
from core.steps.run_benchmarks import RunsShown, runs_of
from core.steps.run_timeline import TimelineShown, timeline_of

router = APIRouter(prefix="/api/amaze", tags=["runs"], dependencies=[Depends(backend_user)])
DbSession = Annotated[Session, Depends(get_db_session)]


@router.get("/loads/{load_id}/timeline", response_model=TimelineShown)
def load_timeline(load_id: UUID, session: DbSession):
    return read(session, lambda: timeline_of(session, load_id))


@router.get("/feeds/{feed_id}/runs", response_model=RunsShown)
def feed_runs(feed_id: UUID, session: DbSession):
    return read(session, lambda: runs_of(session, feed_id, now=datetime.now(UTC)))
