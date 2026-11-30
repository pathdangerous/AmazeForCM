"""Phase 7.25, T4: suggested defects (plan docs/plans/phase-7.25.md, assumption 15). Any backend role; no model call.

GET  /api/amaze/defects/suggestions            referred groups, recurring patterns, missed deliveries, rules failing loads in a row
POST /api/amaze/defects/suggestions/dismiss    one dismissal per source and marker (a newer occurrence may be suggested again)

Raising from a suggestion is the ordinary POST /api/amaze/defects. Registered before the defect-by-id routes of
apps/api/routers/defect_pages.py, so "suggestions" is never read as a defect id.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict
from sqlalchemy.orm import Session

from apps.api.deps import backend_user, get_app_settings, get_db_session
from apps.api.transactions import in_transaction, read
from core.domain.defect import SourceKind
from core.steps.defect_suggestions import DismissResult, SuggestionsResult, dismiss_suggestion, suggest_defects
from ports.config import Settings
from ports.identity.base import User

router = APIRouter(prefix="/api/amaze", tags=["defects"])
DbSession = Annotated[Session, Depends(get_db_session)]
Person = Annotated[User, Depends(backend_user)]
AppSettings = Annotated[Settings, Depends(get_app_settings)]


@router.get("/defects/suggestions", response_model=SuggestionsResult)
def suggested(session: DbSession, user: Person, settings: AppSettings) -> SuggestionsResult:
    return read(session, lambda: suggest_defects(session, settings=settings))


class DismissBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source_kind: SourceKind
    source_ref: str
    marker: str = ""
    note: str | None = None


@router.post("/defects/suggestions/dismiss", response_model=DismissResult)
def dismiss(body: DismissBody, session: DbSession, user: Person) -> DismissResult:
    return in_transaction(session, lambda: dismiss_suggestion(
        session, user=user, source_kind=body.source_kind, source_ref=body.source_ref, marker=body.marker, note=body.note))
