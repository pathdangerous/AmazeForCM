"""DefectRepository (phase 7.25, migration 0042; plan docs/plans/phase-7.25.md, assumptions 4 and 5).

A defect and its `raised` event are written together; every later change is one more event. The current state is read from the
view defect_current (the newest events), never kept anywhere else. Rows are only ever inserted: the lifecycle and the one open
defect per source are the database's rules (trg_defect_events_a_guard); the steps check them first and answer with a typed
outcome. Repositories flush and never commit.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Sequence
from typing import Any
from uuid import UUID

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from core.domain.defect import OPEN_STATUSES, Defect, DefectEvent
from core.repositories.errors import DefectNotFound
from core.repositories.tables import DefectDismissalRow, DefectEventRow, DefectRow

CURRENT = text("SELECT * FROM defect_current")


class DefectRepository:
    def __init__(self, session: Session):
        self._session = session

    # ---------------------------------------------------------------- writes

    def create(self, *, title: str, source_kind: str, source_ref: str, feed_id: UUID | None, feed_code: str | None,
               product_id: UUID | None, product_code: str | None, rule_key: str | None, element_key: str | None,
               severity: str, owner: str, created_by: str, description: str, evidence: dict[str, Any]) -> Defect:
        """The defect and its `raised` event, in one flush. The description and the evidence are copied into the event."""
        row = DefectRow(title=title, source_kind=source_kind, source_ref=source_ref, feed_id=feed_id, feed_code=feed_code,
                        product_id=product_id, product_code=product_code, rule_key=rule_key, element_key=element_key,
                        severity=severity, owner=owner, created_by=created_by)
        self._session.add(row)
        self._session.flush()
        self.add_event(row.id, "raised", from_value=None, to_value="open", actor=created_by,
                       detail={"description": description, "evidence": evidence})
        return self.get(row.id)

    def add_event(self, defect_id: UUID, event: str, *, from_value: str | None, to_value: str | None, actor: str,
                  note: str | None = None, related_defect_id: UUID | None = None,
                  detail: dict[str, Any] | None = None) -> DefectEvent:
        row = DefectEventRow(defect_id=defect_id, event=event, from_value=from_value, to_value=to_value, actor=actor, note=note,
                             related_defect_id=related_defect_id, detail=detail or {})
        self._session.add(row)
        self._session.flush()
        return DefectEvent.model_validate(row)

    def dismiss(self, *, source_kind: str, source_ref: str, marker: str, dismissed_by: str, note: str | None) -> None:
        self._session.add(DefectDismissalRow(source_kind=source_kind, source_ref=source_ref, marker=marker,
                                             dismissed_by=dismissed_by, note=note))
        self._session.flush()

    def lock_source(self, source_kind: str, source_ref: str) -> None:
        """The advisory lock on one source, until the transaction ends (plan, assumption 20): the first lock a step takes."""
        self._session.execute(text("SELECT pg_advisory_xact_lock(hashtext('defect-source:' || :k || '|' || :r))"),
                              {"k": source_kind, "r": source_ref})

    def lock(self, defect_id: UUID) -> None:
        """The advisory lock on one defect, until the transaction ends: taken after the source lock when both are needed."""
        self._session.execute(text("SELECT pg_advisory_xact_lock(hashtext('defect:' || :d))"), {"d": str(defect_id)})

    # ---------------------------------------------------------------- reads

    def get(self, defect_id: UUID) -> Defect:
        row = self._session.execute(text("SELECT * FROM defect_current WHERE id = :d"), {"d": defect_id}).mappings().first()
        if row is None:
            raise DefectNotFound(f"No defect with id {defect_id}")
        return Defect.model_validate(dict(row))

    def get_by_number(self, number: str) -> Defect:
        row = self._session.execute(text("SELECT * FROM defect_current WHERE number = :n"), {"n": number}).mappings().first()
        if row is None:
            raise DefectNotFound(f"No defect numbered {number}")
        return Defect.model_validate(dict(row))

    def list_all(self) -> list[Defect]:
        """Every defect, newest first. # shortcut: the page filters in Python; upgrade to SQL filters past a few thousand defects."""
        rows = self._session.execute(text("SELECT * FROM defect_current ORDER BY seq DESC")).mappings().all()
        return [Defect.model_validate(dict(r)) for r in rows]

    def for_source(self, source_kind: str, source_ref: str) -> list[Defect]:
        """Every defect ever raised on a source, newest first."""
        rows = self._session.execute(text(
            "SELECT * FROM defect_current WHERE source_kind = :k AND source_ref = :r ORDER BY seq DESC"),
            {"k": source_kind, "r": source_ref}).mappings().all()
        return [Defect.model_validate(dict(r)) for r in rows]

    def open_for_source(self, source_kind: str, source_ref: str) -> Defect | None:
        return next((d for d in self.for_source(source_kind, source_ref) if d.status in OPEN_STATUSES), None)

    def events(self, defect_id: UUID) -> list[DefectEvent]:
        """Oldest first."""
        rows = self._session.scalars(select(DefectEventRow).where(DefectEventRow.defect_id == defect_id)
                                     .order_by(DefectEventRow.seq))
        return [DefectEvent.model_validate(r) for r in rows]

    def events_of(self, defect_ids: Sequence[UUID]) -> dict[UUID, list[DefectEvent]]:
        found: dict[UUID, list[DefectEvent]] = defaultdict(list)
        rows = self._session.scalars(select(DefectEventRow).where(DefectEventRow.defect_id.in_(list(defect_ids)))
                                     .order_by(DefectEventRow.seq))
        for row in rows:
            found[row.defect_id].append(DefectEvent.model_validate(row))
        return found

    def dismissed(self, source_kind: str, source_ref: str) -> set[str]:
        """The markers dismissed for one source."""
        return set(self._session.scalars(select(DefectDismissalRow.marker).where(
            DefectDismissalRow.source_kind == source_kind, DefectDismissalRow.source_ref == source_ref)))

    def dismissed_markers(self) -> set[tuple[str, str, str]]:
        return {(r.source_kind, r.source_ref, r.marker) for r in self._session.scalars(select(DefectDismissalRow))}
