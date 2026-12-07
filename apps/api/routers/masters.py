"""Phase 7.37a: the Masters page, read only (plan docs/plans/phase-7.37a.md, A19). No model call, no write.

GET /api/amaze/masters/securities?q=           any backend role: securities_listed.
GET /api/amaze/masters/securities/{internal_id} any backend role: security_shown; 404 (security_not_found) for an unknown ID.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from apps.api.deps import backend_user, get_db_session
from apps.api.transactions import read
from core.steps.masters_page import SecuritiesListed, SecurityShown, securities_list, security_detail

router = APIRouter(prefix="/api/amaze/masters", tags=["masters"], dependencies=[Depends(backend_user)])
DbSession = Annotated[Session, Depends(get_db_session)]


@router.get("/securities", response_model=SecuritiesListed)
def list_securities(session: DbSession, q: str | None = None):
    return read(session, lambda: securities_list(session, q=q))


@router.get("/securities/{internal_id}", response_model=SecurityShown)
def show_security(internal_id: str, session: DbSession):
    return read(session, lambda: security_detail(session, internal_id))
