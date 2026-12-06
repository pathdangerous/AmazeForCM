"""RuleErrorRepository: the rules of a scheduled load that raised or ran past the time limit (phase 7.33b, migration 0048).

Append-only. The engine writes them with the load's records (record_load); step 15 holds a load that has any. Flushes, never
commits.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict
from sqlalchemy import select
from sqlalchemy.orm import Session

from core.repositories.tables import RuleErrorRow as Row


class RuleError(BaseModel):
    model_config = ConfigDict(frozen=True, from_attributes=True)

    load_id: UUID
    rule_key: str
    error: str
    at: datetime


class RuleErrorRepository:
    def __init__(self, session: Session):
        self._session = session

    def add_many(self, *, feed_id: UUID, load_id: UUID, errors: Sequence[dict]) -> None:
        """`errors`: {rule_key, error, at (ISO text)} each, as the validated stage's detail holds them."""
        for e in errors:
            self._session.add(Row(feed_id=feed_id, load_id=load_id, rule_key=e["rule_key"], error=e["error"],
                                  at=datetime.fromisoformat(e["at"])))
        self._session.flush()

    def for_loads(self, load_ids: Sequence[UUID]) -> dict[UUID, list[RuleError]]:
        found: dict[UUID, list[RuleError]] = {}
        if not load_ids:
            return found
        for row in self._session.scalars(select(Row).where(Row.load_id.in_(list(load_ids))).order_by(Row.rule_key)):
            found.setdefault(row.load_id, []).append(RuleError.model_validate(row))
        return found

    def for_load(self, load_id: UUID) -> list[RuleError]:
        return self.for_loads([load_id]).get(load_id, [])
