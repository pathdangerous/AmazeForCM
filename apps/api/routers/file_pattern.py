"""Phase 7.35: a drop-folder feed's file-name pattern (plan docs/plans/phase-7.35.md). No model call.

GET  /api/amaze/feeds/{feed_id}/file-pattern   any backend role: file_pattern_shown (the version in force, every version, and
                                               the drop folder's files the pattern does not match, listed after the read with
                                               no database connection held).
POST /api/amaze/feeds/{feed_id}/file-pattern   the backend team: file_pattern_saved (a new version) or pattern_unchanged; 422
                                               no_date_token, token_twice, unknown_token, path_in_pattern or not_a_drop_folder,
                                               in words.
"""

from __future__ import annotations

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from apps.api.deps import backend_team_user, backend_user, get_app_settings, get_db_session
from apps.api.transactions import in_transaction, read
from core.domain.file_pattern import FilePatternInput
from core.repositories.feeds import FeedRepository
from core.steps.file_pattern import FilePatternSaved, FilePatternShown, PatternUnchanged, file_pattern_of, set_file_pattern
from ports.config import Settings
from ports.connectors.dropzone import not_matching
from ports.identity.base import User

router = APIRouter(prefix="/api/amaze", tags=["file-pattern"], dependencies=[Depends(backend_user)])
DbSession = Annotated[Session, Depends(get_db_session)]


@router.get("/feeds/{feed_id}/file-pattern", response_model=FilePatternShown)
def get_file_pattern(feed_id: UUID, session: DbSession, settings: Annotated[Settings, Depends(get_app_settings)]):
    shown, source_ref = read(session, lambda: (file_pattern_of(session, feed_id), FeedRepository(session).get(feed_id).source_ref))
    pattern = shown.current.pattern if shown.current else None
    if pattern is None or source_ref is None:
        return shown
    return shown.model_copy(update={"not_matching": not_matching(settings.dropzone_root, source_ref, pattern)})


@router.post("/feeds/{feed_id}/file-pattern", response_model=FilePatternSaved | PatternUnchanged)
def save_file_pattern(feed_id: UUID, body: FilePatternInput, session: DbSession,
                      user: Annotated[User, Depends(backend_team_user)]):
    return in_transaction(session, lambda: set_file_pattern(session, feed_id=feed_id, pattern=body.pattern, user=user))
