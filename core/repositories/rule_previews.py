"""rule_previews (phase 7.38, migration 0058): one row per "Preview affected rows" of a rule built from words. Append-only; the
database checks who wrote it, the proposal, the file and the SHA-256 (amaze_guard_rule_preview). Flushes; never commits."""

from __future__ import annotations

import hashlib
from datetime import datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict
from sqlalchemy import select
from sqlalchemy.orm import Session

from core.repositories.tables import RulePreviewRow


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


class RulePreview(BaseModel):
    model_config = ConfigDict(from_attributes=True, frozen=True)

    id: UUID
    created_at: datetime
    feed_id: UUID
    proposal_id: UUID
    user_id: str
    sql: str
    sql_sha256: str
    spec: dict[str, Any]
    fetch_id: UUID
    file_sha256: str
    rows: int
    flagged: int


class RulePreviewRepository:
    def __init__(self, session: Session):
        self._session = session

    def add(self, *, feed_id: UUID, proposal_id: UUID, user_id: str, sql: str, spec: dict[str, Any], fetch_id: UUID,
            file_sha256: str, rows: int, flagged: int) -> RulePreview:
        row = RulePreviewRow(feed_id=feed_id, proposal_id=proposal_id, user_id=user_id, sql=sql, sql_sha256=sha256_text(sql),
                             spec=spec, fetch_id=fetch_id, file_sha256=file_sha256, rows=rows, flagged=flagged)
        self._session.add(row)
        self._session.flush()
        return RulePreview.model_validate(row)

    def get(self, preview_id: UUID) -> RulePreview | None:
        row = self._session.get(RulePreviewRow, preview_id)
        return RulePreview.model_validate(row) if row else None

    def latest(self, proposal_id: UUID) -> RulePreview | None:
        row = self._session.scalars(select(RulePreviewRow).where(RulePreviewRow.proposal_id == proposal_id)
                                    .order_by(RulePreviewRow.created_at.desc(), RulePreviewRow.id).limit(1)).first()
        return RulePreview.model_validate(row) if row else None
