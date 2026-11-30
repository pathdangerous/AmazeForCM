"""Phase 7.24: Monitoring (plan docs/plans/phase-7.24.md). Read only, no model call, any backend role.

GET /api/amaze/monitoring?date=   one row per registered feed for a UTC day (today by default): its schedule and that day's
                                  delivery, last load, held loads, open exception groups and drift findings, last pipeline
                                  run, next expected delivery, consumers and severity; and the last 20 alerts.
"""

from __future__ import annotations

from datetime import date as Date
from typing import Annotated

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from apps.api.deps import backend_user, get_app_settings, get_db_session
from apps.api.transactions import read
from core.steps.monitoring import MonitoringResult, monitoring_for
from ports.config import Settings

router = APIRouter(prefix="/api/amaze", tags=["monitoring"], dependencies=[Depends(backend_user)])
DbSession = Annotated[Session, Depends(get_db_session)]


@router.get("/monitoring", response_model=MonitoringResult)
def monitoring(session: DbSession, settings: Annotated[Settings, Depends(get_app_settings)],
               day: Annotated[Date | None, Query(alias="date")] = None) -> MonitoringResult:
    return read(session, lambda: monitoring_for(session, day=day, settings=settings))
