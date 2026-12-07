"""MasterSourceRepository: a feed's master-source versions (phase 7.37a, migration 0055). Append-only; the database checks the
version and one current source per kind and provider. Repositories flush but never commit; the step locks the feed row, then
the advisory lock the guard takes too."""

from __future__ import annotations

from uuid import UUID

from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from core.domain.master_source import MasterSourceVersion
from core.repositories.tables import FeedMasterSourceRow as Row
from core.repositories.tables import FeedRow


class MasterSourceRepository:
    def __init__(self, session: Session):
        self._session = session

    def lock(self) -> None:
        """One change of any feed's master source at a time, so two feeds cannot both become the source."""
        self._session.execute(text("SELECT pg_advisory_xact_lock(hashtext('amaze_master_sources'))"))

    def add_version(self, *, feed_id: UUID, kind: str | None, provider: str | None, decided_by: str) -> MasterSourceVersion:
        latest = self.current(feed_id)
        row = Row(feed_id=feed_id, version=(latest.version if latest else 0) + 1, kind=kind, provider=provider,
                  decided_by=decided_by)
        self._session.add(row)
        self._session.flush()
        self._session.refresh(row)  # created_at is the database's clock
        return MasterSourceVersion.model_validate(row)

    def current(self, feed_id: UUID) -> MasterSourceVersion | None:
        row = self._session.scalars(select(Row).where(Row.feed_id == feed_id).order_by(Row.version.desc()).limit(1)).first()
        return None if row is None else MasterSourceVersion.model_validate(row)

    def list_for_feed(self, feed_id: UUID) -> list[MasterSourceVersion]:
        rows = self._session.scalars(select(Row).where(Row.feed_id == feed_id).order_by(Row.version))
        return [MasterSourceVersion.model_validate(r) for r in rows]

    def source_feed(self, *, kind: str, provider: str) -> tuple[UUID, str] | None:
        """(feed id, feed code) of the feed whose current version is this kind and provider, if any."""
        latest = (select(Row.feed_id, func.max(Row.version).label("version")).group_by(Row.feed_id).subquery())
        found = self._session.execute(
            select(Row.feed_id, FeedRow.code).join(latest, (latest.c.feed_id == Row.feed_id) & (latest.c.version == Row.version))
            .join(FeedRow, FeedRow.id == Row.feed_id).where(Row.kind == kind, Row.provider == provider)).first()
        return None if found is None else (found[0], found[1])
