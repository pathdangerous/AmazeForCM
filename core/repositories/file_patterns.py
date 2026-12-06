"""FilePatternRepository: a drop-folder feed's file-name pattern versions (phase 7.35, migration 0052). Append-only; the database
checks the version and the connector. Repositories flush but never commit; the step locks the feed row first."""

from __future__ import annotations

from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from core.domain.file_pattern import FilePatternVersion
from core.repositories.tables import FeedFilePatternRow as Row


class FilePatternRepository:
    def __init__(self, session: Session):
        self._session = session

    def add_version(self, *, feed_id: UUID, pattern: str | None, decided_by: str) -> FilePatternVersion:
        latest = self.current(feed_id)
        row = Row(feed_id=feed_id, version=(latest.version if latest else 0) + 1, pattern=pattern, decided_by=decided_by)
        self._session.add(row)
        self._session.flush()
        self._session.refresh(row)  # created_at is the database's clock
        return FilePatternVersion.model_validate(row)

    def current(self, feed_id: UUID) -> FilePatternVersion | None:
        row = self._session.scalars(select(Row).where(Row.feed_id == feed_id).order_by(Row.version.desc()).limit(1)).first()
        return None if row is None else FilePatternVersion.model_validate(row)

    def list_for_feed(self, feed_id: UUID) -> list[FilePatternVersion]:
        rows = self._session.scalars(select(Row).where(Row.feed_id == feed_id).order_by(Row.version))
        return [FilePatternVersion.model_validate(r) for r in rows]
