"""RunEventRepository: the two times of a run nothing else records (phase 7.40, migration 0060): the arrival check and each
dependent feed told. Append-only; the database checks the load belongs to the feed and that each is written once. Flushes,
never commits; the caller owns the transaction."""

from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from core.repositories.tables import RunEventRow


class RunEventRepository:
    def __init__(self, session: Session):
        self._session = session

    def add(self, *, feed_id: UUID, load_id: UUID, event: str, at: datetime, detail: dict[str, Any]) -> None:
        self._session.add(RunEventRow(feed_id=feed_id, load_id=load_id, event=event, at=at, detail=detail))
        self._session.flush()

    def told(self, load_id: UUID, dependent: UUID) -> bool:
        """Whether the dependent feed was already told on this load."""
        return self._session.scalars(select(RunEventRow.id).where(
            RunEventRow.load_id == load_id, RunEventRow.event == "dependent_told",
            RunEventRow.detail["feed_id"].astext == str(dependent)).limit(1)).first() is not None

    def for_load(self, load_id: UUID) -> list[RunEventRow]:
        return list(self._session.scalars(select(RunEventRow).where(RunEventRow.load_id == load_id)
                                          .order_by(RunEventRow.at, RunEventRow.created_at)))
