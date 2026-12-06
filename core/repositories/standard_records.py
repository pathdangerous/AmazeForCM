"""StandardRecordRepository: the rows of a loaded file in the standard model (step 13, phase 6). Append-only;
trg_standard_records_b_load (migration 0018, G11) lets a record in only for a received load of its feed."""

from __future__ import annotations

from collections.abc import Iterator, Sequence
from uuid import UUID

from sqlalchemy import any_, func, select, text
from sqlalchemy.orm import Session

from core.domain.load import StandardRecord, StandardRecordDraft
from core.repositories.tables import StandardRecordRow as Row


class StandardRecordRepository:
    def __init__(self, session: Session):
        self._session = session

    def add_many(self, *, load_id: UUID, feed_id: UUID, records: Sequence[StandardRecordDraft]) -> int:
        """Insert the records of one load; returns how many."""
        self._session.add_all(Row(load_id=load_id, feed_id=feed_id, **record.model_dump()) for record in records)
        self._session.flush()
        return len(records)

    def count(self, load_id: UUID) -> int:
        return self._session.scalar(select(func.count()).select_from(Row).where(Row.load_id == load_id)) or 0

    def count_flagged(self, load_id: UUID) -> int:
        """The records of the load that at least one rule flagged."""
        return self._session.scalar(select(func.count()).select_from(Row).where(
            Row.load_id == load_id, func.cardinality(Row.flags) > 0)) or 0

    def count_waived(self, load_id: UUID) -> int:
        """Phase 7.14: records with no flag and at least one waived exception (counted as unflagged in the score)."""
        return self._session.scalar(select(func.count()).select_from(Row).where(
            Row.load_id == load_id, func.cardinality(Row.flags) == 0, func.cardinality(Row.waived) > 0)) or 0

    def waived_counts(self, load_id: UUID) -> dict[str, int]:
        """Phase 7.14: per rule key, the exceptions of the load a waiver took out of the flags."""
        rows = self._session.execute(text(
            "SELECT k, count(*) FROM standard_records, unnest(waived) AS u(k) WHERE load_id = :l GROUP BY k"),
            {"l": load_id})
        return {rule: n for rule, n in rows}

    def flagged_row_numbers(self, load_id: UUID, rule_key: str, limit: int = 5) -> list[int]:
        """The first `limit` file row numbers the rule flagged in the load, ascending."""
        query = (select(Row.row_number).where(Row.load_id == load_id, rule_key == any_(Row.flags))
                 .order_by(Row.row_number).limit(limit))
        return list(self._session.scalars(query))

    def rule_counts(self, load_id: UUID, rule_key: str) -> tuple[int, int, int]:
        """Phase 7.20: (records, records the rule flagged, records a waiver took the rule's flag out of)."""
        return tuple(self._session.execute(select(
            func.count(), func.count().filter(rule_key == any_(Row.flags)),
            func.count().filter(rule_key == any_(Row.waived))).where(Row.load_id == load_id)).one())

    def rule_rows(self, load_id: UUID, rule_key: str, *, failing_only: bool, offset: int,
                  limit: int) -> list[StandardRecord]:
        """Phase 7.20: one page by row number; with failing_only, the records the rule flagged."""
        query = select(Row).where(Row.load_id == load_id)
        if failing_only:
            query = query.where(rule_key == any_(Row.flags))
        query = query.order_by(Row.row_number).offset(offset).limit(limit)
        return [StandardRecord.model_validate(r) for r in self._session.scalars(query)]

    def flagged_value_counts(self, load_id: UUID, rule_key: str, column: str) -> list[tuple[str | None, int]]:
        """Phase 7.30: each value of one column, as text, among the records the rule flagged, with its row count."""
        rows = self._session.execute(text(
            'SELECT "values" ->> CAST(:k AS text) AS v, count(*) FROM standard_records '
            "WHERE load_id = CAST(:l AS uuid) AND CAST(:r AS text) = ANY(flags) GROUP BY 1"),
            {"k": column, "l": str(load_id), "r": rule_key})
        return [(v, n) for v, n in rows]

    def distinct_values(self, load_id: UUID, key: str) -> list[str]:
        """Phase 7.32b: every distinct, non-empty value of one element in the load, as text, sorted (a reference table)."""
        return list(self._session.scalars(text(
            'SELECT v FROM (SELECT DISTINCT "values" ->> CAST(:k AS text) AS v FROM standard_records '
            "WHERE load_id = CAST(:l AS uuid)) t WHERE v IS NOT NULL AND v <> '' ORDER BY v"),
            {"k": key, "l": str(load_id)}))

    def low_cardinality_values(self, load_id: UUID | str, keys: Sequence[str], *, max_values: int = 20,
                               max_length: int = 40) -> dict[str, list[str]]:
        """Phase 7.27: for each text column in `keys` that holds at most `max_values` distinct values in the load, every
        one of them at most `max_length` characters, those values, sorted. A column with more, a longer value or a
        non-text value gets no entry. Read per column and per call (shortcut: a scan each, cache when a product is big)."""
        found: dict[str, list[str]] = {}
        for key in keys:
            values = self._session.scalars(text(
                'SELECT v FROM (SELECT DISTINCT "values" ->> CAST(:k AS text) AS v FROM standard_records '
                "WHERE load_id = CAST(:l AS uuid) AND jsonb_typeof(\"values\" -> CAST(:k AS text)) = 'string') t "
                "WHERE v IS NOT NULL ORDER BY v LIMIT :n"), {"k": key, "l": str(load_id), "n": max_values + 1}).all()
            if 0 < len(values) <= max_values and all(len(v) <= max_length for v in values):
                found[key] = list(values)
        return found

    def iter_for_load(self, load_id: UUID, limit: int | None = None, batch: int = 1000) -> Iterator[StandardRecord]:
        """Every record of the load (or the first `limit`), by row number, read in batches."""
        query = select(Row).where(Row.load_id == load_id).order_by(Row.row_number)
        if limit is not None:
            query = query.limit(limit)
        for row in self._session.scalars(query.execution_options(yield_per=batch)):
            yield StandardRecord.model_validate(row)

    def list_for_load(self, load_id: UUID, limit: int = 50) -> list[StandardRecord]:
        """By row number."""
        query = select(Row).where(Row.load_id == load_id).order_by(Row.row_number).limit(limit)
        return [StandardRecord.model_validate(r) for r in self._session.scalars(query)]
