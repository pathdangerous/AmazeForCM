"""SlaRepository: a feed's SLA versions (phase 7.31, migration 0047; phase 7.39, migration 0059). Append-only; the database
checks the version, the events and the ladder. Repositories flush but never commit; the caller owns the transaction. The step
locks the feed row first, so two changes of one feed wait for each other.

Phase 7.39: a version is stored as its events (sla_config_events) and ladder rows (sla_ladder_steps), on teams. A 7.31-shaped
body (SlaInput) is still written as sla_levels and converted on the same version by the database's own function,
amaze_sla_convert_0059 (plan, assumption 11): one conversion, the migration's."""

from __future__ import annotations

import json
from collections.abc import Mapping
from uuid import UUID

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from core.domain.sla import CONFIGURABLE, EVENTS, SIDES, EventSla, LadderStep, SlaConfig, SlaInput, SlaTableInput
from core.repositories.tables import SlaConfigEventRow, SlaConfigRow, SlaLadderStepRow, SlaLevelRow, SlaEventTypeRow


class SlaRepository:
    def __init__(self, session: Session):
        self._session = session

    def add_version(self, *, feed_id: UUID, sla: SlaTableInput | SlaInput, decided_by: str,
                    names: Mapping[str, str] | None = None) -> SlaConfig:
        """`names`: user id -> display name, for the one-member teams a 7.31 body converts to (default: the user id)."""
        latest = self._latest_row(feed_id)
        row = SlaConfigRow(feed_id=feed_id, version=(latest.version if latest else 0) + 1, decided_by=decided_by, note=sla.note,
                           running_long_minutes=(sla.running_long_minutes if isinstance(sla, SlaInput)
                                                 else (e.sla_minutes if (e := sla.event("running_long")) else None)))
        self._session.add(row)
        self._session.flush()
        if isinstance(sla, SlaInput):
            self._add_levels(row, sla)
            self._session.execute(text("SELECT amaze_sla_convert_0059(:c, CAST(:n AS jsonb), :b)"),
                                  {"c": row.id, "n": json.dumps(dict(names or {})), "b": decided_by})
        else:
            self._add_table(row, sla)
        self._session.refresh(row)  # created_at is the database's clock
        return self._config(row)

    def _add_levels(self, row: SlaConfigRow, sla: SlaInput) -> None:
        for side in SIDES:
            for event in EVENTS:
                for level in sla.levels(event, side):  # in order: the guard needs each level after the one before
                    self._session.add(SlaLevelRow(feed_id=row.feed_id, sla_config_id=row.id, event=event, level=level.level,
                                                  minutes=level.minutes, recipients=list(level.recipients), side=side,
                                                  contacts=list(level.contacts)))
                    self._session.flush()

    def _add_table(self, row: SlaConfigRow, sla: SlaTableInput) -> None:
        for e in sla.events:
            self._session.add(SlaConfigEventRow(feed_id=row.feed_id, sla_config_id=row.id, event=e.event,
                                                sla_minutes=e.sla_minutes))
        self._session.flush()  # the events first: a ladder row needs its event configured
        for e in sla.events:
            for side in SIDES:
                for _n, _after, steps in e.levels(side):  # in order: the guard needs each level after the one before
                    for step in steps:
                        self._session.add(SlaLadderStepRow(
                            feed_id=row.feed_id, sla_config_id=row.id, event=e.event, side=side, level=step.level,
                            after_minutes=step.after, team_id=step.team_id, channels=list(step.channels), impact=step.impact))
                        self._session.flush()

    def _latest_row(self, feed_id: UUID) -> SlaConfigRow | None:
        return self._session.scalars(select(SlaConfigRow).where(SlaConfigRow.feed_id == feed_id)
                                     .order_by(SlaConfigRow.version.desc()).limit(1)).first()

    def current(self, feed_id: UUID) -> SlaConfig | None:
        row = self._latest_row(feed_id)
        return None if row is None else self._config(row)

    def get(self, config_id: UUID) -> SlaConfig:
        return self._config(self._session.get(SlaConfigRow, config_id))

    def list_for_feed(self, feed_id: UUID) -> list[SlaConfig]:
        """Every version of the feed, oldest first."""
        rows = self._session.scalars(select(SlaConfigRow).where(SlaConfigRow.feed_id == feed_id).order_by(SlaConfigRow.version))
        return [self._config(r) for r in rows]

    def catalogue(self) -> list[SlaEventTypeRow]:
        return list(self._session.scalars(select(SlaEventTypeRow).order_by(SlaEventTypeRow.position)))

    def _config(self, row: SlaConfigRow) -> SlaConfig:
        events = {e.event: e for e in self._session.scalars(
            select(SlaConfigEventRow).where(SlaConfigEventRow.sla_config_id == row.id))}
        steps = self._session.scalars(select(SlaLadderStepRow).where(SlaLadderStepRow.sla_config_id == row.id).order_by(
            SlaLadderStepRow.event, SlaLadderStepRow.side, SlaLadderStepRow.level, SlaLadderStepRow.created_at,
            SlaLadderStepRow.id)).all()
        table = [EventSla.model_construct(
            event=code, sla_minutes=events[code].sla_minutes,
            ladder=[LadderStep.model_construct(level=s.level, after=s.after_minutes, side=s.side, team_id=s.team_id,
                                               channels=list(s.channels), impact=s.impact) for s in steps if s.event == code])
            for code in CONFIGURABLE if code in events]
        # model_construct: a stored version is what the database accepted; the input's checks ran before it was written
        return SlaConfig.model_construct(id=row.id, feed_id=row.feed_id, version=row.version, created_at=row.created_at,
                                         decided_by=row.decided_by, note=row.note, events=table)
