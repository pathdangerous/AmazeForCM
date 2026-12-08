"""Click a rule, see its rows (phase 7.20, plan docs/plans/phase-7.20.md). Read only: no model call, no write.

Two sources, one answer:
  a) a rule proposal that is not approved: its SQL runs in the sandbox on the feed's latest fetched file, through the
     feed's approved configuration, the way the back-test reads a delivery (draft_rows(): no session, no connection held
     while the file is read and the rule runs);
  b) an approved rule: the flags of the feed's newest load that has records (load_rows(): no SQL runs).
Outcomes (rule 3): rows_shown, rule_not_found, no_file, sql_refused.
Phase 7.30: rows_shown also carries `distribution`, the failing rows' values of one column with their row counts (the
rule's first element column, or the one asked for): the top 20 by count then value, and one count for all the others.
"""

from __future__ import annotations

import tempfile
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from types import SimpleNamespace
from typing import Annotated, Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from core.domain.rules import RuleReference
from core.engine.curate import curated_rows_sql, curated_sql, match_header, uncast_sql
from core.engine.passthrough import json_value
from core.engine.references import ReferenceNotReleased, ReferenceTable, read_references
from core.engine.sandbox import FileUnreadable, RuleFailed, RuleRefused, Sandbox
from core.repositories.configuration import MappingRepository, RuleRepository
from core.repositories.errors import ProposalNotFound
from core.repositories.glossary import GlossaryRepository
from core.repositories.loads import LoadRepository
from core.repositories.proposals import ProposalRepository
from core.repositories.source_fetches import SourceFetchRepository
from core.repositories.standard_records import StandardRecordRepository
from core.repositories.transformations import TransformationRepository
from core.steps.result import StepResult
from ports.storage.base import BlobNotFound, BlobStore


class RuleInfo(BaseModel):
    model_config = ConfigDict(frozen=True)

    rule_key: str
    description: str
    sql: str
    element_keys: list[str]
    references: list[RuleReference] = Field(default_factory=list)  # 7.32b: the other feeds' data it reads


class ColumnInfo(BaseModel):
    model_config = ConfigDict(frozen=True)

    key: str
    affected: bool


class RowInfo(BaseModel):
    model_config = ConfigDict(frozen=True)

    row: int
    values: dict[str, Any]
    passes: bool  # false for a failing row and for a waived one
    waived: bool


class Counts(BaseModel):
    model_config = ConfigDict(frozen=True)

    rows: int
    failing: int
    waived: int
    shown: int  # the rows the filter keeps (all rows, or the failing ones)


TOP_VALUES = 20


class ValueCount(BaseModel):
    model_config = ConfigDict(frozen=True)

    value: str | None
    rows: int


class Distribution(BaseModel):
    model_config = ConfigDict(frozen=True)

    column: str
    values: list[ValueCount]
    others: int  # failing rows whose value is not listed


class RowsShown(StepResult):
    outcome: Literal["rows_shown"] = "rows_shown"
    rule: RuleInfo
    source: Literal["draft", "load"]
    load_id: UUID | None
    columns: list[ColumnInfo]
    rows: list[RowInfo]
    counts: Counts
    page: int
    size: int
    distribution: Distribution | None = None  # None: no column to count (no element column and none asked for)


class RuleNotFound(StepResult):
    outcome: Literal["rule_not_found"] = "rule_not_found"


class NoFile(StepResult):
    outcome: Literal["no_file"] = "no_file"
    reason: str


class SqlRefused(StepResult):
    outcome: Literal["sql_refused"] = "sql_refused"
    reason: str


RuleRowsResult = Annotated[RowsShown | RuleNotFound | NoFile | SqlRefused | ReferenceNotReleased,
                           Field(discriminator="outcome")]


@dataclass(frozen=True)
class DraftPlan:
    """Read from the database, then the session ends: what the sandbox needs, and nothing that holds a connection."""

    rule: RuleInfo
    file_ref: str | None
    columns: tuple  # SimpleNamespace(source_field, element_key, data_type), in mapping order
    steps_of: dict  # source field in lower case -> the approved (or draft) transformation steps
    references: dict = field(default_factory=dict)  # 7.32b: what the rule's references read, by table


@dataclass(frozen=True)
class LoadPlan:
    feed_id: UUID
    rule: RuleInfo


def rule_rows_plan(session: Session, rule_id: UUID) -> DraftPlan | LoadPlan | RuleNotFound:
    """Read only. A `rules` row id or an approved rule proposal id is source (b); any other rule proposal is source (a)."""
    stored = RuleRepository(session).get(rule_id)
    proposals = ProposalRepository(session)
    try:
        proposal = proposals.get(stored.proposal_id if stored else rule_id)
    except ProposalNotFound:
        return RuleNotFound()
    if proposal.kind != "rule" or proposal.feed_id is None:
        return RuleNotFound()
    payload = proposal.payload
    rule = RuleInfo(rule_key=payload["rule_key"], description=stored.description if stored else payload["description"],
                    sql=stored.sql if stored else payload["sql"], element_keys=list(payload.get("element_keys", [])),
                    references=payload.get("references", []))
    if stored is not None or proposal.status == "approved":
        return LoadPlan(feed_id=proposal.feed_id, rule=rule)
    fetch = SourceFetchRepository(session).latest_fetched(proposal.feed_id)
    return draft_plan(session, proposal.feed_id, rule, file_ref=fetch.blob_ref if fetch else None)


def draft_plan(session: Session, feed_id: UUID, rule: RuleInfo, *, file_ref: str | None) -> DraftPlan:
    """Read only. The draft is the rule; the mappings and transformations are the feed's approved ones. Phase 7.38: also the
    preview of a rule built from words, on the file it names."""
    glossary = GlossaryRepository(session)
    columns = tuple(SimpleNamespace(source_field=m.source_field, element_key=m.element_key,
                                    data_type=glossary.get_current(m.element_key).data_type)
                    for m in MappingRepository(session).current_for_feed(feed_id))
    return DraftPlan(rule=rule, file_ref=file_ref, columns=columns,
                     steps_of={t.source_field.lower(): tuple(t.steps)
                               for t in TransformationRepository(session).current_for_feed(feed_id)},
                     references=read_references(session, rule.references))


def _counted_column(rule: RuleInfo, asked: str | None, keys: list[str]) -> str | None:
    wanted = asked if asked is not None else next((k for k in rule.element_keys if k in keys), None)
    return wanted if wanted in keys else None


def _by_value(value: str | None) -> tuple:
    """Numbers as numbers, then text, then empty."""
    if value is None:
        return (2, 0.0, "")
    try:
        number = float(value)
    except ValueError:
        return (1, 0.0, value)
    return (0, number, value) if number == number else (1, 0.0, value)  # "nan" is text


def _distribution(column: str, counts: Counter) -> Distribution:
    ordered = sorted(counts.items(), key=lambda item: (-item[1], _by_value(item[0])))
    return Distribution(column=column, values=[ValueCount(value=v, rows=n) for v, n in ordered[:TOP_VALUES]],
                        others=sum(n for _, n in ordered[TOP_VALUES:]))


def _shown(rule: RuleInfo, source: Literal["draft", "load"], load_id: UUID | None, keys: list[str], rows: list[RowInfo],
           counts: Counts, page: int, size: int, distribution: Distribution | None = None) -> RowsShown:
    affected = [k for k in dict.fromkeys(rule.element_keys) if k in keys]  # the rule's columns first, in its own order
    columns = [ColumnInfo(key=k, affected=True) for k in affected]
    columns += [ColumnInfo(key=k, affected=False) for k in keys if k not in affected]
    return RowsShown(rule=rule, source=source, load_id=load_id, columns=columns, rows=rows, counts=counts, page=page,
                     size=size, distribution=distribution)


def draft_rows(plan: DraftPlan, *, blob_store: BlobStore, rule_timeout_seconds: float, failing_only: bool, page: int,
               size: int, column: str | None = None) -> RowsShown | NoFile | SqlRefused | ReferenceNotReleased:
    """Source (a). No session: the file is read through BlobStore.get() and the rule runs in the locked sandbox, with the
    references it declares loaded first (7.32b)."""
    for ref in plan.rule.references:
        read = plan.references.get(ref.table)
        if not isinstance(read, ReferenceTable):
            return read if isinstance(read, ReferenceNotReleased) else ReferenceNotReleased(
                table=ref.table, feed_code=ref.feed_code, element_key=ref.element_key, reason="It was not read.")
    if plan.file_ref is None:
        return NoFile(reason="The feed has no fetched file yet: there is no file to run the rule on.")
    if not plan.columns:
        return NoFile(reason="The feed has no mapped column to read its file through.")
    try:
        content = blob_store.get(plan.file_ref)
    except BlobNotFound:
        return NoFile(reason="The feed's latest file is no longer stored.")
    box = Sandbox(timeout_seconds=rule_timeout_seconds)
    try:
        with tempfile.TemporaryDirectory(prefix="amaze-rule-rows-") as folder:
            path = Path(folder) / "file.csv"
            path.write_bytes(content)
            try:
                box.load_csv(path)
            except FileUnreadable as exc:
                return NoFile(reason=f"DuckDB could not read the file: {exc}")
        header = [r[0] for r in box.execute("DESCRIBE raw") if r[0] != "_row"]
        found, missing, _ = match_header(plan.columns, header, plan.steps_of)
        if missing:
            return NoFile(reason=f"{len(missing)} mapped column(s) are not in the file: {', '.join(missing)}")
        if box.execute("SELECT count(*) FROM raw")[0][0] == 0:
            return NoFile(reason="The file has no data rows.")
        box.execute(curated_sql(found))
        uncast = sum(len(box.execute(uncast_sql(f))) for f in found)
        if uncast:
            return NoFile(reason=f"{uncast} value(s) do not cast to their element's type")
        keys = [f.element_key for f in found]
        # shortcut: the whole curated table of one file is held for this request (rows are read before lock());
        # upgrade to a paged read if a file ever outgrows memory.
        curated = box.execute(curated_rows_sql(found))
        for table in dict.fromkeys(ref.table for ref in plan.rule.references):
            box.load_reference(plan.references[table])
        box.lock()
        try:
            flagged = set(box.run_rule(plan.rule.sql, [ref.table for ref in plan.rule.references]))
        except (RuleRefused, RuleFailed) as exc:
            return SqlRefused(reason=str(exc))
    finally:
        box.close()
    every = [RowInfo(row=int(r[0]), values={k: json_value(v) for k, v in zip(keys, r[1:], strict=True)},
                     passes=int(r[0]) not in flagged, waived=False) for r in curated]
    kept = [r for r in every if not r.passes] if failing_only else every
    start = (page - 1) * size
    counts = Counts(rows=len(every), failing=len(flagged), waived=0, shown=len(kept))
    counted, spread = _counted_column(plan.rule, column, keys), None
    if counted is not None:
        spread = _distribution(counted, Counter(None if r.values[counted] is None else str(r.values[counted])
                                                for r in every if not r.passes))
    return _shown(plan.rule, "draft", None, keys, kept[start:start + size], counts, page, size, spread)


def load_rows(session: Session, plan: LoadPlan, *, failing_only: bool, page: int, size: int,
              column: str | None = None) -> RowsShown | NoFile:
    """Source (b). Read only; the flags and waivers the engine wrote, and no rule runs."""
    load = LoadRepository(session).latest_with_records(plan.feed_id)
    if load is None:
        return NoFile(reason="The feed has no loaded file yet: no row has been checked by this rule.")
    records = StandardRecordRepository(session)
    key = plan.rule.rule_key
    total, failing, waived = records.rule_counts(load.id, key)
    page_of = records.rule_rows(load.id, key, failing_only=failing_only, offset=(page - 1) * size, limit=size)
    rows = [RowInfo(row=r.row_number, values=r.values, passes=key not in r.flags and key not in r.waived,
                     waived=key in r.waived)
            for r in page_of]
    keys = list(page_of[0].values) if page_of else []
    counts = Counts(rows=total, failing=failing, waived=waived, shown=failing if failing_only else total)
    first = records.rule_rows(load.id, key, failing_only=False, offset=0, limit=1)  # the columns, whatever the page
    counted, spread = _counted_column(plan.rule, column, list(first[0].values) if first else []), None
    if counted is not None:
        spread = _distribution(counted, Counter(dict(records.flagged_value_counts(load.id, key, counted))))
    return _shown(plan.rule, "load", load.id, keys, rows, counts, page, size, spread)
