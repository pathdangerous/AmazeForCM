"""SlaRepository: a feed's SLA versions and their levels (phase 7.31, migration 0047). Append-only; the database checks the
version, the ladder and the recipients. Repositories flush but never commit; the caller owns the transaction. The step locks
the feed row first, so two changes of one feed wait for each other."""

from __future__ import annotations

from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from core.domain.sla import EVENTS, SIDES, SideLevels, SlaConfig, SlaInput, SlaLevel
from core.repositories.tables import SlaConfigRow, SlaLevelRow


class SlaRepository:
    def __init__(self, session: Session):
        self._session = session

    def add_version(self, *, feed_id: UUID, sla: SlaInput, decided_by: str) -> SlaConfig:
        latest = self.current(feed_id)
        row = SlaConfigRow(feed_id=feed_id, version=(latest.version if latest else 0) + 1, decided_by=decided_by, note=sla.note,
                           running_long_minutes=sla.running_long_minutes)
        self._session.add(row)
        self._session.flush()
        for side in SIDES:
            for event in EVENTS:
                for level in sla.levels(event, side):  # in order: the guard needs each level after the one before
                    self._session.add(SlaLevelRow(feed_id=feed_id, sla_config_id=row.id, event=event, level=level.level,
                                                  minutes=level.minutes, recipients=list(level.recipients), side=side,
                                                  contacts=list(level.contacts)))
                    self._session.flush()
        self._session.refresh(row)  # created_at is the database's clock
        return self._config(row)

    def current(self, feed_id: UUID) -> SlaConfig | None:
        row = self._session.scalars(select(SlaConfigRow).where(SlaConfigRow.feed_id == feed_id)
                                    .order_by(SlaConfigRow.version.desc()).limit(1)).first()
        return None if row is None else self._config(row)

    def get(self, config_id: UUID) -> SlaConfig:
        return self._config(self._session.get(SlaConfigRow, config_id))

    def list_for_feed(self, feed_id: UUID) -> list[SlaConfig]:
        """Every version of the feed, oldest first."""
        rows = self._session.scalars(select(SlaConfigRow).where(SlaConfigRow.feed_id == feed_id).order_by(SlaConfigRow.version))
        return [self._config(r) for r in rows]

    def _config(self, row: SlaConfigRow) -> SlaConfig:
        levels = self._session.scalars(select(SlaLevelRow).where(SlaLevelRow.sla_config_id == row.id)
                                       .order_by(SlaLevelRow.event, SlaLevelRow.level)).all()
        def side(name: str) -> dict[str, list[SlaLevel]]:
            return {e: [SlaLevel(level=lv.level, minutes=lv.minutes, recipients=list(lv.recipients), contacts=list(lv.contacts))
                        for lv in levels if lv.event == e and lv.side == name] for e in EVENTS}

        return SlaConfig(id=row.id, feed_id=row.feed_id, version=row.version, created_at=row.created_at,
                         decided_by=row.decided_by, note=row.note, running_long_minutes=row.running_long_minutes,
                         sender=SideLevels(**side("sender")), **side("receiver"))
