"""ImpactRecordRepository: one row per change and feed (phase 7.23, migration 0041). Insert only; nothing is ever changed."""

from __future__ import annotations

from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from core.domain.impact import ImpactRecord
from core.repositories.tables import ImpactRecordRow as Row


class ImpactRecordRepository:
    def __init__(self, session: Session):
        self._session = session

    def add_once(self, *, change_key: str, kind: str, feed_id: UUID, feed_code: str, product_code: str, severity: str,
                 approved_by: str, summary: str, detail: dict[str, Any]) -> bool:
        """Write the record unless this change was already recorded for this feed. True: it is new (the caller tells people
        now); False: it was recorded before (nobody is told again). The unique key decides, so two requests at once cannot both
        be new."""
        statement = (insert(Row).values(change_key=change_key, kind=kind, feed_id=feed_id, feed_code=feed_code,
                                        product_code=product_code, severity=severity, approved_by=approved_by,
                                        summary=summary, detail=detail)
                     .on_conflict_do_nothing(index_elements=[Row.change_key]).returning(Row.id))
        return self._session.execute(statement).scalar_one_or_none() is not None

    def list_for_feed(self, feed_id: UUID, limit: int = 20) -> list[ImpactRecord]:
        """Newest first."""
        query = select(Row).where(Row.feed_id == feed_id).order_by(Row.created_at.desc(), Row.id).limit(limit)
        return [ImpactRecord.model_validate(r) for r in self._session.scalars(query)]
