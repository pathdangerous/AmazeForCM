"""Phase 7.25, T5: what the Defects page reads (plan docs/plans/phase-7.25.md, assumptions 12 and 18). Any backend role; read only.

GET /api/amaze/defects         the list with its filters, the counts of every defect and the SLA
GET /api/amaze/defects/{id}    one defect: its evidence, timeline and the moves open to it

Registered after apps/api/routers/defect_suggestions.py, so "suggestions" is never read as a defect id.
"""

from __future__ import annotations

from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from apps.api.deps import backend_user, get_app_settings, get_db_session
from apps.api.transactions import read
from core.domain.defect import DefectSeverity, DefectStatus, SourceKind
from core.steps.defect_page import DefectsResult, DetailResult, defect_detail, list_defects
from ports.config import Settings
from ports.identity.base import User

router = APIRouter(prefix="/api/amaze", tags=["defects"])
DbSession = Annotated[Session, Depends(get_db_session)]
Person = Annotated[User, Depends(backend_user)]
AppSettings = Annotated[Settings, Depends(get_app_settings)]


@router.get("/defects", response_model=DefectsResult)
def defects(session: DbSession, user: Person, settings: AppSettings, status: DefectStatus | Literal["active"] | None = None,
            severity: DefectSeverity | None = None, feed: str | None = None, assignee: str | None = None,
            source: SourceKind | None = None, age: Annotated[int | None, Query(ge=-1)] = None,
            page: Annotated[int, Query(ge=1)] = 1) -> DefectsResult:
    return read(session, lambda: list_defects(session, settings=settings, status=status, severity=severity, feed=feed,
                                              assignee=assignee, source=source, age=age, page=page))


@router.get("/defects/{defect_id}", response_model=DetailResult)
def defect(defect_id: UUID, session: DbSession, user: Person, settings: AppSettings) -> DetailResult:
    return read(session, lambda: defect_detail(session, defect_id, settings=settings))
