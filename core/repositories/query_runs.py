"""QueryRunRepository (phase 7.27, T3): the append-only record of every run of a consumer's query (migration 0045). No foreign key:
a run outlives its product and feed."""

from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy.orm import Session

from core.repositories.tables import QueryRunRow


class QueryRunRepository:
    def __init__(self, session: Session):
        self._session = session

    def add(self, **fields: Any) -> QueryRunRow:
        row = QueryRunRow(**fields)
        self._session.add(row)
        self._session.flush()
        return row

    def get(self, run_id: UUID) -> QueryRunRow | None:
        return self._session.get(QueryRunRow, run_id)

    def last_run_at(self, saved_query_ids: list[UUID]) -> dict[UUID, datetime]:
        """When each saved query last ran (a view or a file); a query that never ran has no entry."""
        from sqlalchemy import func, select

        rows = self._session.execute(select(QueryRunRow.saved_query_id, func.max(QueryRunRow.created_at)).where(
            QueryRunRow.saved_query_id.in_(saved_query_ids)).group_by(QueryRunRow.saved_query_id))
        return dict(rows.all())
