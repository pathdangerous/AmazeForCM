"""ApiKeyRepository (phase 7.34, T2; migration 0051): the API keys of saved queries. Only the SHA-256 of a key is stored; the key
itself never reaches this module. The tables are append-only: a key is written once, then its events (`created`, `revoked`).
The one lock is advisory, taken before a key's events are read."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.orm import Session


@dataclass(frozen=True)
class ApiKeyCurrent:
    """A row of the view api_key_current."""

    id: UUID
    owner_id: str
    saved_query_id: UUID
    label: str
    key_hash: str
    created_at: datetime
    revoked_at: datetime | None
    revoked: bool


COLUMNS = "id, owner_id, saved_query_id, label, key_hash, created_at, revoked_at, revoked"


class ApiKeyRepository:
    def __init__(self, session: Session):
        self._session = session

    def lock(self, key_id: UUID) -> None:
        self._session.execute(text("SELECT pg_advisory_xact_lock(hashtext('api-key:' || :k))"), {"k": str(key_id)})

    def create(self, *, owner_id: str, saved_query_id: UUID, label: str, key_hash: str) -> UUID:
        key_id = self._session.execute(text("INSERT INTO api_keys (owner_id, saved_query_id, label, key_hash) "
                                            "VALUES (:o, :q, :l, :h) RETURNING id"),
                                       {"o": owner_id, "q": saved_query_id, "l": label, "h": key_hash}).scalar_one()
        self._event(key_id, "created", owner_id)
        return key_id

    def revoke(self, key_id: UUID, *, by: str) -> None:
        self._event(key_id, "revoked", by)

    def _event(self, key_id: UUID, event: str, by: str) -> None:
        self._session.execute(text("INSERT INTO api_key_events (api_key_id, event, by) VALUES (:k, :e, :b)"),
                              {"k": key_id, "e": event, "b": by})

    def get(self, key_id: UUID) -> ApiKeyCurrent | None:
        row = self._session.execute(text(f"SELECT {COLUMNS} FROM api_key_current WHERE id = :k"), {"k": key_id}).first()
        return None if row is None else ApiKeyCurrent(*row)

    def by_hash(self, key_hash: str) -> ApiKeyCurrent | None:
        row = self._session.execute(text(f"SELECT {COLUMNS} FROM api_key_current WHERE key_hash = :h"), {"h": key_hash}).first()
        return None if row is None else ApiKeyCurrent(*row)

    def for_saved_query(self, saved_query_id: UUID) -> list[ApiKeyCurrent]:
        rows = self._session.execute(text(f"SELECT {COLUMNS} FROM api_key_current WHERE saved_query_id = :q "
                                          "ORDER BY created_at, id"), {"q": saved_query_id})
        return [ApiKeyCurrent(*r) for r in rows]

    def last_used(self, key_ids: list[UUID]) -> dict[UUID, datetime]:
        """When each key last answered a call (its newest query_runs row); a key never used has no entry."""
        rows = self._session.execute(text("SELECT api_key_id, max(created_at) FROM query_runs WHERE api_key_id = ANY(:ids) "
                                          "GROUP BY api_key_id"), {"ids": key_ids})
        return dict(rows.all())
