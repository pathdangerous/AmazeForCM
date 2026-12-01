"""SavedQueryRepository (phase 7.27, T4; migration 0045): a user's saved queries, versioned and never deleted. The tables are
append-only: Edit is a new version, Archive is an event. A saved query names its product by id and code with no foreign key, so it
outlives the product. The one lock is advisory, taken before the next version is read."""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.orm import Session


@dataclass(frozen=True)
class SavedCurrent:
    """A row of the view saved_query_current: the latest version of one saved query."""

    id: UUID
    owner_id: str
    product_id: UUID
    product_code: str
    created_at: datetime
    updated_at: datetime
    version: int
    name: str
    spec: dict[str, Any]
    spec_hash: str
    labels: dict[str, str]
    archived: bool


COLUMNS = ("id, owner_id, product_id, product_code, created_at, updated_at, version, name, spec, spec_hash, labels, archived")


class SavedQueryRepository:
    def __init__(self, session: Session):
        self._session = session

    def lock(self, saved_id: UUID) -> None:
        """The advisory lock on one saved query, until the transaction ends: taken before its next version is read."""
        self._session.execute(text("SELECT pg_advisory_xact_lock(hashtext('saved-query:' || :q))"), {"q": str(saved_id)})

    def create(self, *, owner_id: str, product_id: UUID, product_code: str) -> UUID:
        return self._session.execute(text("INSERT INTO saved_queries (owner_id, product_id, product_code) "
                                          "VALUES (:o, :p, :c) RETURNING id"),
                                     {"o": owner_id, "p": product_id, "c": product_code}).scalar_one()

    def add_version(self, saved_id: UUID, *, version: int, name: str, spec: dict[str, Any], spec_hash: str, labels: dict[str, str],
                    request: str | None, proposal_id: UUID | None, created_by: str) -> None:
        self._session.execute(text(
            "INSERT INTO saved_query_versions (saved_query_id, version, name, spec, spec_hash, labels, request, proposal_id, "
            "created_by) VALUES (:q, :v, :n, CAST(:s AS jsonb), :h, CAST(:l AS jsonb), :r, :p, :b)"),
            {"q": saved_id, "v": version, "n": name, "s": json.dumps(spec), "h": spec_hash, "l": json.dumps(labels),
             "r": request, "p": proposal_id, "b": created_by})

    def archive(self, saved_id: UUID, *, by: str) -> None:
        self._session.execute(text("INSERT INTO saved_query_events (saved_query_id, event, by) VALUES (:q, 'archived', :b)"),
                              {"q": saved_id, "b": by})

    def get(self, saved_id: UUID) -> SavedCurrent | None:
        row = self._session.execute(text(f"SELECT {COLUMNS} FROM saved_query_current WHERE id = :q"), {"q": saved_id}).first()
        return None if row is None else SavedCurrent(*row)

    def list_for(self, owner_id: str) -> list[SavedCurrent]:
        """The owner's saved queries that are not archived, the most recently changed first."""
        rows = self._session.execute(text(f"SELECT {COLUMNS} FROM saved_query_current WHERE owner_id = :o AND NOT archived "
                                          "ORDER BY updated_at DESC, id"), {"o": owner_id})
        return [SavedCurrent(*r) for r in rows]
