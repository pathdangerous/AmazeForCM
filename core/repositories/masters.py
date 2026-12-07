"""MasterRepository: the security master's tables (phase 7.37a, migration 0055). Append-only; the database checks each row's
released load, versions, fields and identifier types. Repositories flush but never commit; the step locks the feed row, then
the advisory lock 'amaze_security_master'."""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from typing import Any
from uuid import UUID

from sqlalchemy import func, select, text
from sqlalchemy.dialects.postgresql import distinct_on
from sqlalchemy.orm import Session

from core.repositories.tables import (
    FeedRow,
    GoldHierarchyRow,
    MasteringRunRow,
    MatchConflictDecisionRow,
    MatchConflictRow,
    SecurityEquityRow,
    SecurityEventRow,
    SecurityGoldRow,
    SecurityIssuerRow,
    SecurityMasterRow,
    SecurityRow,
    SecuritySourceValueRow,
    SecurityXrefRow,
)

# Phase 7.37c: the master tables whose rows name a security and a feed (migration 0057's delete refusal reads the same list).
NAMING_ROWS = (SecuritySourceValueRow, SecurityGoldRow, SecurityXrefRow, SecurityMasterRow, SecurityEquityRow,
               SecurityIssuerRow, SecurityEventRow, MatchConflictDecisionRow)

SECTION_ROWS = {"security_master": SecurityMasterRow, "security_equity": SecurityEquityRow,
                "security_issuer": SecurityIssuerRow}


class MasterRepository:
    def __init__(self, session: Session):
        self._session = session

    def lock(self) -> None:
        """One mastering at a time: securities are shared across the loads of a provider."""
        self._session.execute(text("SELECT pg_advisory_xact_lock(hashtext('amaze_security_master'))"))

    # ---------------------------------------------------------------- reads

    def run_for(self, load_id: UUID) -> MasteringRunRow | None:
        return self._session.scalars(select(MasteringRunRow).where(MasteringRunRow.load_id == load_id)).first()

    def ids_of(self, provider: str) -> dict[str, str]:
        """provider id -> internal id, every security of the provider."""
        rows = self._session.execute(select(SecurityRow.provider_id, SecurityRow.internal_id)
                                     .where(SecurityRow.provider == provider))
        return {p: i for p, i in rows}

    def current_fields(self, table: str) -> dict[str, tuple[int, dict[str, Any]]]:
        """internal id -> (version, fields) of the latest version in the table."""
        row = SECTION_ROWS[table]
        latest = (select(row.internal_id, row.version, row.fields)
                  .ext(distinct_on(row.internal_id)).order_by(row.internal_id, row.version.desc()))
        return {i: (v, f) for i, v, f in self._session.execute(latest)}

    def current_xref(self) -> dict[tuple[str, str], str]:
        """(internal id, identifier type) -> the latest value."""
        x = SecurityXrefRow
        latest = (select(x.internal_id, x.id_type, x.value).ext(distinct_on(x.internal_id, x.id_type))
                  .order_by(x.internal_id, x.id_type, x.created_at.desc()))
        return {(i, t): v for i, t, v in self._session.execute(latest)}

    def gone(self, internal_ids: Iterable[str] | None = None) -> set[str]:
        """The securities whose latest event is not_in_latest_load (none: in the latest load)."""
        e = SecurityEventRow
        latest = select(e.internal_id, e.event).ext(distinct_on(e.internal_id)).order_by(e.internal_id, e.created_at.desc())
        if internal_ids is not None:
            latest = latest.where(e.internal_id.in_(list(internal_ids)))
        return {i for i, event in self._session.execute(latest) if event == "not_in_latest_load"}

    def count(self) -> int:
        return self._session.scalar(select(func.count()).select_from(SecurityRow)) or 0

    # ---------------------------------------------------------------- writes

    def new_security(self, *, provider: str, provider_id: str, feed_id: UUID, load_id: UUID) -> str:
        internal_id = self._session.scalar(text("SELECT 'AMZ' || lpad(nextval('security_internal_id_seq')::text, 6, '0')"))
        self._session.add(SecurityRow(internal_id=internal_id, provider=provider, provider_id=provider_id, feed_id=feed_id,
                                      first_load_id=load_id))
        self._session.flush()
        return internal_id

    def add_xref(self, rows: Sequence[dict[str, Any]]) -> None:
        self._session.add_all(SecurityXrefRow(**r) for r in rows)
        self._session.flush()

    def add_versions(self, table: str, rows: Sequence[dict[str, Any]]) -> None:
        self._session.add_all(SECTION_ROWS[table](**r) for r in rows)
        self._session.flush()

    def add_events(self, rows: Sequence[dict[str, Any]]) -> None:
        self._session.add_all(SecurityEventRow(**r) for r in rows)
        self._session.flush()

    def add_run(self, **values: Any) -> MasteringRunRow:
        row = MasteringRunRow(**values)
        self._session.add(row)
        self._session.flush()
        return row

    # ---------------------------------------------------------------- match conflicts (phase 7.37b, migration 0056)

    def add_conflict(self, **values: Any) -> MatchConflictRow:
        row = MatchConflictRow(**values)
        self._session.add(row)
        self._session.flush()
        return row

    def conflict(self, conflict_id: UUID) -> MatchConflictRow | None:
        return self._session.get(MatchConflictRow, conflict_id)

    def decision_of(self, conflict_id: UUID) -> MatchConflictDecisionRow | None:
        d = MatchConflictDecisionRow
        return self._session.scalars(select(d).where(d.conflict_id == conflict_id)).first()

    def add_decision(self, **values: Any) -> MatchConflictDecisionRow:
        row = MatchConflictDecisionRow(**values)
        self._session.add(row)
        self._session.flush()
        self._session.refresh(row)  # created_at is the database's clock
        return row

    def conflicts(self) -> list[tuple[MatchConflictRow, MatchConflictDecisionRow | None]]:
        """Every conflict, newest first, with its decision if any."""
        c, d = MatchConflictRow, MatchConflictDecisionRow
        rows = self._session.execute(select(c, d).outerjoin(d, d.conflict_id == c.id)
                                     .order_by(c.created_at.desc(), c.row_number))
        return [(conflict, decision) for conflict, decision in rows]

    def decisions_naming(self, internal_id: str) -> list[tuple[MatchConflictRow, MatchConflictDecisionRow]]:
        c, d = MatchConflictRow, MatchConflictDecisionRow
        rows = self._session.execute(select(c, d).join(d, d.conflict_id == c.id)
                                     .where(d.internal_id == internal_id).order_by(d.created_at))
        return [(conflict, decision) for conflict, decision in rows]

    # ---------------------------------------------------------------- a provider's own copy (phase 7.37c, migration 0057)

    def current_source_values(self, provider: str, *, elements: Iterable[str] | None = None,
                              internal_ids: Iterable[str] | None = None) -> dict[tuple[str, str], SecuritySourceValueRow]:
        """(internal id, element key) -> the latest version of the provider's value."""
        v = SecuritySourceValueRow
        latest = (select(v).where(v.provider == provider).ext(distinct_on(v.internal_id, v.element_key))
                  .order_by(v.internal_id, v.element_key, v.version.desc()))
        if elements is not None:
            latest = latest.where(v.element_key.in_(list(elements)))
        if internal_ids is not None:
            latest = latest.where(v.internal_id.in_(list(internal_ids)))
        return {(r.internal_id, r.element_key): r for r in self._session.scalars(latest)}

    def current_xref_rows(self, internal_ids: Iterable[str] | None = None) -> dict[tuple[str, str], SecurityXrefRow]:
        """(internal id, identifier type) -> the latest row (its value, load, feed and check mark)."""
        x = SecurityXrefRow
        latest = select(x).ext(distinct_on(x.internal_id, x.id_type)).order_by(x.internal_id, x.id_type, x.created_at.desc())
        if internal_ids is not None:
            latest = latest.where(x.internal_id.in_(list(internal_ids)))
        return {(r.internal_id, r.id_type): r for r in self._session.scalars(latest)}

    def current_versions(self, table: str, internal_ids: Iterable[str] | None = None) -> dict[str, Any]:
        """internal id -> the latest version row of the table (its fields, load and feed)."""
        row = SECTION_ROWS[table]
        latest = select(row).ext(distinct_on(row.internal_id)).order_by(row.internal_id, row.version.desc())
        if internal_ids is not None:
            latest = latest.where(row.internal_id.in_(list(internal_ids)))
        return {r.internal_id: r for r in self._session.scalars(latest)}

    def current_gold(self, internal_ids: Iterable[str] | None = None) -> dict[tuple[str, str], SecurityGoldRow]:
        """(internal id, element key) -> the gold row in force."""
        g = SecurityGoldRow
        latest = (select(g).ext(distinct_on(g.internal_id, g.element_key))
                  .order_by(g.internal_id, g.element_key, g.created_at.desc(), g.id))
        if internal_ids is not None:
            latest = latest.where(g.internal_id.in_(list(internal_ids)))
        return {(r.internal_id, r.element_key): r for r in self._session.scalars(latest)}

    def gold_history(self, internal_id: str) -> list[SecurityGoldRow]:
        g = SecurityGoldRow
        return list(self._session.scalars(select(g).where(g.internal_id == internal_id).order_by(g.created_at, g.id)))

    def add_gold(self, rows: Sequence[dict[str, Any]]) -> None:
        self._session.add_all(SecurityGoldRow(**r) for r in rows)
        self._session.flush()

    def all_ids(self) -> list[str]:
        return list(self._session.scalars(select(SecurityRow.internal_id).order_by(SecurityRow.internal_id)))

    def gold_securities_of_feed(self, feed_id: UUID) -> set[str]:
        """The securities whose gold rows took a value from this feed's loads (recomputed after the feed is deleted)."""
        g = SecurityGoldRow
        return set(self._session.scalars(select(g.internal_id).distinct().where(g.feed_id == feed_id)))

    def hierarchies(self) -> list[GoldHierarchyRow]:
        """Every version of the gold copy hierarchy, oldest first (0057 writes version 1)."""
        return list(self._session.scalars(select(GoldHierarchyRow).order_by(GoldHierarchyRow.version)))

    def current_hierarchy(self) -> GoldHierarchyRow:
        return self._session.scalars(select(GoldHierarchyRow).order_by(GoldHierarchyRow.version.desc())).first()

    def add_hierarchy(self, **values: Any) -> GoldHierarchyRow:
        row = GoldHierarchyRow(**values)
        self._session.add(row)
        self._session.flush()
        self._session.refresh(row)  # created_at is the database's clock
        return row

    def add_source_values(self, rows: Sequence[dict[str, Any]]) -> None:
        self._session.add_all(SecuritySourceValueRow(**r) for r in rows)
        self._session.flush()

    def feeds_naming_securities_of(self, feed_id: UUID) -> list[str]:
        """The codes of the other feeds whose master rows name a security this feed first made (it cannot be deleted)."""
        mine = select(SecurityRow.internal_id).where(SecurityRow.feed_id == feed_id)
        feeds: set[UUID] = set()
        for row in NAMING_ROWS:
            feeds |= set(self._session.scalars(select(row.feed_id).distinct()
                                               .where(row.internal_id.in_(mine), row.feed_id != feed_id)))
        if not feeds:
            return []
        return sorted(self._session.scalars(select(FeedRow.code).where(FeedRow.id.in_(feeds))))
