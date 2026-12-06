"""DependencyRepository: a feed's dependency versions, its waits and their closures (phase 7.32a, migration 0049). Append-only;
the database checks the version, self, twice, registered, cycles and one open wait per feed. Repositories flush but never
commit; the caller owns the transaction. The step locks the feed row first, then (for a version) the advisory lock."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date, datetime
from uuid import UUID

from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from core.domain.dependencies import DependencyFeed, DependencyVersion, OpenWait
from core.repositories.tables import DependencyWaitClosureRow, DependencyWaitRow, FeedDependencyRow, FeedRow

DELETED = "(deleted feed)"


class DependencyRepository:
    def __init__(self, session: Session):
        self._session = session

    def lock(self) -> None:
        """The advisory lock the guard takes too: one change of any feed's dependencies at a time, so a cycle cannot be closed
        by two changes at once. Taken after the feed row (lock order)."""
        self._session.execute(text("SELECT pg_advisory_xact_lock(hashtext('amaze_feed_dependencies'))"))

    def feeds(self, ids: Sequence[UUID]) -> list[DependencyFeed]:
        """The named feeds, in the order given; a feed deleted since keeps its id and says so."""
        rows = {r.id: r for r in self._session.scalars(select(FeedRow).where(FeedRow.id.in_(list(ids))))}
        return [DependencyFeed(feed_id=i, code=rows[i].code, name=rows[i].name) if i in rows
                else DependencyFeed(feed_id=i, code=DELETED, name="") for i in ids]

    def add_version(self, *, feed_id: UUID, depends_on: Sequence[UUID], decided_by: str) -> DependencyVersion:
        latest = self.current(feed_id)
        row = FeedDependencyRow(feed_id=feed_id, version=(latest.version if latest else 0) + 1, depends_on=list(depends_on),
                                decided_by=decided_by)
        self._session.add(row)
        self._session.flush()
        self._session.refresh(row)  # created_at is the database's clock
        return self._version(row)

    def current(self, feed_id: UUID) -> DependencyVersion | None:
        row = self._session.scalars(select(FeedDependencyRow).where(FeedDependencyRow.feed_id == feed_id)
                                    .order_by(FeedDependencyRow.version.desc()).limit(1)).first()
        return None if row is None else self._version(row)

    def list_for_feed(self, feed_id: UUID) -> list[DependencyVersion]:
        rows = self._session.scalars(select(FeedDependencyRow).where(FeedDependencyRow.feed_id == feed_id)
                                     .order_by(FeedDependencyRow.version))
        return [self._version(r) for r in rows]

    def current_graph(self) -> dict[UUID, list[UUID]]:
        """Every feed's current list (feeds with none are left out)."""
        latest = (select(FeedDependencyRow.feed_id, func.max(FeedDependencyRow.version).label("v"))
                  .group_by(FeedDependencyRow.feed_id).subquery())
        rows = self._session.execute(select(FeedDependencyRow.feed_id, FeedDependencyRow.depends_on).join(
            latest, (latest.c.feed_id == FeedDependencyRow.feed_id) & (latest.c.v == FeedDependencyRow.version)))
        return {feed_id: list(depends_on) for feed_id, depends_on in rows if depends_on}

    def dependents(self, feed_id: UUID) -> list[UUID]:
        """The feeds whose current version names this one."""
        return sorted((f for f, deps in self.current_graph().items() if feed_id in deps), key=str)

    def open_wait(self, feed_id: UUID) -> OpenWait | None:
        row = self._session.scalars(select(DependencyWaitRow).where(
            DependencyWaitRow.feed_id == feed_id,
            DependencyWaitRow.id.not_in(select(DependencyWaitClosureRow.wait_id)))).first()
        return None if row is None else self._wait(row)

    def open_waits(self) -> list[OpenWait]:
        rows = self._session.scalars(select(DependencyWaitRow).where(
            DependencyWaitRow.id.not_in(select(DependencyWaitClosureRow.wait_id))).order_by(DependencyWaitRow.at))
        return [self._wait(r) for r in rows]

    def waits_open_at(self, feed_ids: Sequence[UUID], as_of: datetime) -> dict[UUID, OpenWait]:
        """The wait of each feed that was open at `as_of`: opened by then and not closed by then."""
        closed = select(DependencyWaitClosureRow.wait_id).where(DependencyWaitClosureRow.closed_at <= as_of)
        rows = self._session.scalars(select(DependencyWaitRow).where(
            DependencyWaitRow.feed_id.in_(list(feed_ids)), DependencyWaitRow.at <= as_of,
            DependencyWaitRow.id.not_in(closed)).order_by(DependencyWaitRow.at))
        return {r.feed_id: self._wait(r) for r in rows}

    def add_wait(self, *, feed_id: UUID, business_date: date, waiting_on: Sequence[UUID], at: datetime) -> OpenWait:
        row = DependencyWaitRow(feed_id=feed_id, business_date=business_date, waiting_on=list(waiting_on), at=at)
        self._session.add(row)
        self._session.flush()
        return self._wait(row)

    def close_wait(self, wait: OpenWait, *, reason: str, detail: str, at: datetime) -> None:
        self._session.add(DependencyWaitClosureRow(feed_id=wait.feed_id, wait_id=wait.id, closed_at=at, reason=reason,
                                                   detail=detail))
        self._session.flush()

    def _version(self, row: FeedDependencyRow) -> DependencyVersion:
        return DependencyVersion(id=row.id, feed_id=row.feed_id, version=row.version, created_at=row.created_at,
                                 decided_by=row.decided_by, depends_on=self.feeds(row.depends_on))

    def _wait(self, row: DependencyWaitRow) -> OpenWait:
        return OpenWait(id=row.id, feed_id=row.feed_id, business_date=row.business_date,
                        waiting_on=self.feeds(row.waiting_on), at=row.at)
