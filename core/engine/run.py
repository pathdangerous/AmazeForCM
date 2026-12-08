"""Step 13, the run engine: raw -> curated -> validated -> standard model (phase 6 plan, assumptions 14 to 20).

Rule 2: deterministic code only. No model call, no import of agents or ports.llm. The engine takes its whole
configuration from MappingRepository.current_for_feed() and RuleRepository.current_for_feed() (phase 5 note 1);
an unmapped column is not loaded.

Three parts, as for the fetch and the profile, so no database connection is held while the file is read or a
rule runs:
    plan_load(session, load_id)       reads (ArrivalNotChecked for a scheduled load step 12 has not passed): the
                                      load, the feed, the current mappings and rules, the element
                                      types, and whether a scheduled load's configuration still is the one the
                                      latest go-live approved. The caller then ends the transaction.
    execute_load(plan, blob_store=..) no session: BlobStore.get() and the DuckDB sandbox. Never raises for an
                                      expected case: a failed stage is a FailedRolledBack result.
    record_load(session, plan, ..)    locks the feed row, then the load row, checks the load is still received,
                                      and writes the stage rows, the standard records and the status in one
                                      savepoint; if that write fails, the savepoint is rolled back and the
                                      completed stages, a failed `standard` stage and failed_rolled_back are
                                      written instead. A failed file leaves no standard record.

Each stage's result is a typed StageCompleted or FailedRolledBack. A value that does not cast to its element's
type holds the whole file (assumption 16); a rule flags rows and never fails the load, but a rule whose SQL errors
or times out does (assumption 17), except in a scheduled load (phase 7.33b): there it is a rule_errors row, the other rules
run, the records are kept, and step 15 holds the load. Approved transformations (transform.py) and the feed's duplicate-key policy act in
the curated stage (phase 7.8 task 4.2); mastering is the pass-through marked in passthrough.py.
"""

from __future__ import annotations

import tempfile
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated, Any, Literal
from uuid import UUID

import duckdb
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from core.domain.load import STAGES, Load, LoadStageDraft, Stage, StandardRecordDraft
from core.domain.transformation import TransformStep
from core.engine.curate import (
    Found,
    curated_rows_sql,
    curated_sql,
    duplicate_probe_sql,
    keep_last_sql,
    key_columns_found,
    match_header,
    uncast_sql,
)
from core.domain.rules import RuleReference
from core.engine.passthrough import PASS_THROUGH, PASS_THROUGH_APPLIED, json_value
from core.engine.pattern import value_pattern
from core.engine.references import ReferenceData, ReferenceTable, not_released_text, read_references
from core.engine.sandbox import FileUnreadable, RuleFailed, RuleRefused, Sandbox
from core.engine.transform import label_of, quoted
from core.repositories.configuration import MappingRepository, RuleRepository
from core.repositories.errors import ArrivalNotChecked, FeedNotRegistered, LoadNotReceived
from core.repositories.exception_resolutions import ExceptionResolutionRepository
from core.repositories.feeds import FeedRepository
from core.repositories.glossary import GlossaryRepository
from core.repositories.go_lives import GoLiveRepository
from core.repositories.loads import LoadRepository
from core.repositories.proposals import ProposalRepository
from core.repositories.rule_errors import RuleErrorRepository
from core.repositories.standard_records import StandardRecordRepository
from core.repositories.transformations import KeyPolicyRepository, TransformationRepository
from core.steps.result import StepResult
from ports.storage.base import BlobNotFound, BlobStore

FIRST_UNCAST = 5  # the values listed when a file is held for values that do not cast
FIRST_DUPLICATES = 5  # the duplicated keys listed when a file is held for them
MAX_DROPPED_LISTED = 1000  # the dropped row numbers kept in a stage's detail (the count is always exact)
DUPLICATE_RULE_KEY = "duplicate_key"  # the flag of the `flag` policy, recorded like a rule's
EMPTY_FILE_MESSAGE = "The file has a header and no data rows."  # phase 7.39: the SLA check names this failure empty_file
PASSING_ARRIVALS = ("on_time_complete", "additive_parked")  # step 12's outcomes after which a load goes on


class StageCompleted(StepResult):
    outcome: Literal["stage_completed"] = "stage_completed"
    stage: Stage
    rows_in: int
    rows_out: int
    detail: dict[str, Any]


class FailedRolledBack(StepResult):
    outcome: Literal["failed_rolled_back"] = "failed_rolled_back"
    stage: Stage
    reason: str  # a code (values_do_not_cast, rule_failed, ...); the sentence is detail["message"]
    detail: dict[str, Any]
    rows_in: int = 0


RunResult = Annotated[StageCompleted | FailedRolledBack, Field(discriminator="outcome")]


class MappedColumn(BaseModel):
    model_config = ConfigDict(frozen=True)

    source_field: str
    element_key: str
    data_type: str
    mapping_id: UUID


class RuleToRun(BaseModel):
    model_config = ConfigDict(frozen=True)

    rule_id: UUID
    rule_key: str
    sql: str
    references: list[RuleReference] = Field(default_factory=list)  # 7.32b: the ref_ tables it declares


class TransformationToRun(BaseModel):
    model_config = ConfigDict(frozen=True)

    transformation_id: UUID
    source_field: str
    steps: list[TransformStep]


class KeyPolicyToRun(BaseModel):
    """What a load does with duplicated keys. key_columns are source field names, matched to the mapped columns."""

    model_config = ConfigDict(frozen=True)

    policy: Literal["hold", "keep_last", "flag"]
    key_columns: list[str]


class WaiverToRun(BaseModel):
    """Phase 7.14: a current waiver of the feed (an approved, recorded exception fix): a flag of this rule on a row whose
    value pattern (over these elements) is this one becomes a waived exception of the new record."""

    model_config = ConfigDict(frozen=True)

    rule_key: str
    element_keys: list[str]
    pattern: str


class LoadPlan(BaseModel):
    """What one load needs, read in a transaction the caller then ends."""

    model_config = ConfigDict(frozen=True)

    load: Load
    columns: list[MappedColumn]
    rules: list[RuleToRun]
    configuration_changed: bool  # a scheduled load whose configuration is not the latest go-live's
    transformations: list[TransformationToRun] = Field(default_factory=list)
    key_policy: KeyPolicyToRun | None = None  # None: no key columns, so no duplicate check
    waivers: list[WaiverToRun] = Field(default_factory=list)  # a scheduled load's: not part of the go-live (Q2)
    # 7.32b: what the rules' references read when the load started, by table (read_references); a table missing here is
    # not released
    references: dict[str, ReferenceData] = Field(default_factory=dict)


class LoadOutcome(BaseModel):
    """What execute_load found: the stage results (the last may be a failure), the records of a loaded file,
    and when each stage began and ended."""

    model_config = ConfigDict(frozen=True)

    stages: list[RunResult]
    records: list[StandardRecordDraft]
    timings: dict[str, tuple[datetime, datetime]]
    executed_sql: list[str] = Field(default_factory=list)  # every statement the sandbox ran (T3: code shown = code run)

    @property
    def failed(self) -> FailedRolledBack | None:
        last = self.stages[-1]
        return last if isinstance(last, FailedRolledBack) else None


class LoadRun(BaseModel):
    model_config = ConfigDict(frozen=True)

    load: Load
    stages: list[RunResult]


def _failed(stage: Stage, reason: str, message: str, *, rows_in: int = 0, **detail: Any) -> FailedRolledBack:
    return FailedRolledBack(stage=stage, reason=reason, rows_in=rows_in, detail={"message": message, **detail})


# ---------------------------------------------------------------- plan


def plan_load(session: Session, load_id: UUID) -> LoadPlan:
    """Read only. LoadNotFound, LoadNotReceived, FeedNotRegistered."""
    load = LoadRepository(session).get(load_id)
    if load.status != "received":
        raise LoadNotReceived(f"Load {load_id} is {load.status}, not received")
    if load.purpose == "scheduled" and load.arrival_outcome not in PASSING_ARRIVALS:  # step 12 comes first
        raise ArrivalNotChecked(f"Scheduled load {load_id} has not passed step 12 (arrival outcome: "
                                f"{load.arrival_outcome or 'none'}); it is not run")
    feed = FeedRepository(session).get(load.feed_id)
    if feed.stage != "registered":
        raise FeedNotRegistered(f"Feed {feed.code!r} is {feed.stage}; only a registered feed is loaded")
    config = configuration_of(session, feed.id)
    changed, waivers = False, []
    if load.purpose == "scheduled":  # assumption 15: loaded only as the latest go-live approved it
        changed = configuration_changed(session, feed.id, config)
        waivers = [WaiverToRun(rule_key=r.rule_key, element_keys=list(r.element_keys), pattern=r.pattern)
                   for r in ExceptionResolutionRepository(session).current_waivers(feed.id)]
    return LoadPlan(load=load, configuration_changed=changed, columns=config.columns, rules=config.rules,
                    transformations=config.transformations, key_policy=config.key_policy, waivers=waivers,
                    references=references_of(session, config.rules))


def references_of(session: Session, rules: list[RuleToRun]) -> dict[str, ReferenceData]:
    """Read only (7.32b): the data of every reference the rules declare, read now (when the load starts)."""
    return read_references(session, [ref for rule in rules for ref in rule.references])


def configuration_changed(session: Session, feed_id: UUID, config: Configuration | None = None) -> bool:
    """Read only: the feed's current mappings, rules and transformations are not the latest go-live's (or it has none)."""
    config = config or configuration_of(session, feed_id)
    live = GoLiveRepository(session).latest(feed_id)
    return (live is None or set(live.mapping_ids) != {c.mapping_id for c in config.columns}
            or set(live.rule_ids) != {r.rule_id for r in config.rules}
            or set(live.transformation_ids) != {t.transformation_id for t in config.transformations})


class Configuration(BaseModel):
    """The approved configuration a load runs (and the code generated from it): the one place it is read (T3)."""

    model_config = ConfigDict(frozen=True)

    columns: list[MappedColumn]
    rules: list[RuleToRun]
    transformations: list[TransformationToRun]
    key_policy: KeyPolicyToRun | None


def configuration_of(session: Session, feed_id: UUID) -> Configuration:
    """Read only: the current mappings, rules and transformations and the key policy of the feed."""
    glossary = GlossaryRepository(session)
    mappings = MappingRepository(session).current_for_feed(feed_id)
    return Configuration(
        columns=[MappedColumn(source_field=m.source_field, element_key=m.element_key, mapping_id=m.id,
                              data_type=glossary.get_current(m.element_key).data_type) for m in mappings],
        rules=[RuleToRun(rule_id=r.id, rule_key=r.rule_key, sql=r.sql, references=list(r.references))
               for r in RuleRepository(session).current_for_feed(feed_id)],
        transformations=[TransformationToRun(transformation_id=t.id, source_field=t.source_field, steps=list(t.steps))
                         for t in TransformationRepository(session).current_for_feed(feed_id)],
        key_policy=_key_policy(session, feed_id))


def _key_policy(session: Session, feed_id: UUID) -> KeyPolicyToRun | None:
    """The feed's latest key policy; none set: `flag` on the key columns of the latest approved profile summary
    (its payload's `key_columns`, source field names; a summary without the key means none)."""
    chosen = KeyPolicyRepository(session).current(feed_id)
    if chosen is not None:
        return KeyPolicyToRun(policy=chosen.policy, key_columns=list(chosen.key_columns))
    approved = ProposalRepository(session).list_for_feed(feed_id, "profile_summary", "approved")
    columns = [str(c) for c in (approved[-1].payload.get("key_columns") or [])] if approved else []
    return KeyPolicyToRun(policy="flag", key_columns=columns) if columns else None


# ---------------------------------------------------------------- execute (no session)


def execute_load(plan: LoadPlan, *, blob_store: BlobStore, rule_timeout_seconds: float) -> LoadOutcome:
    """No database. The stages in order, stopping at the first that fails."""
    stages: list[RunResult] = []
    timings: dict[str, tuple[datetime, datetime]] = {}
    records: list[StandardRecordDraft] = []
    box = Sandbox(timeout_seconds=rule_timeout_seconds)
    state: dict[str, Any] = {}
    try:
        with tempfile.TemporaryDirectory(prefix="amaze-load-") as folder:
            steps = (("raw", lambda: _raw(plan, blob_store, box, Path(folder) / "file.csv", state)),
                     ("curated", lambda: _curated(plan, box, state)),
                     ("validated", lambda: _validated(plan, box, state)),
                     ("standard", lambda: _standard(state, records, plan.waivers)))
            for name, step in steps:
                started = datetime.now(UTC)
                result = step()
                timings[name] = (started, datetime.now(UTC))
                stages.append(result)
                if isinstance(result, FailedRolledBack):
                    records.clear()
                    break
    finally:
        box.close()
    return LoadOutcome(stages=stages, records=records, timings=timings, executed_sql=list(box.executed))


def _raw(plan: LoadPlan, blobs: BlobStore, box: Sandbox, path: Path, state: dict) -> RunResult:
    load = plan.load
    if plan.configuration_changed:
        return _failed("raw", "configuration_changed_since_go_live",
                       "The mappings, rules or transformations are not the ones the latest go-live approved; "
                       "a new go-live is needed.",
                       mapping_ids=sorted(str(c.mapping_id) for c in plan.columns),
                       rule_ids=sorted(str(r.rule_id) for r in plan.rules),
                       transformation_ids=sorted(str(t.transformation_id) for t in plan.transformations))
    try:
        content = blobs.get(load.file_ref)
    except BlobNotFound:
        return _failed("raw", "file_missing", f"The file is missing from the store: {load.file_ref}")
    path.write_bytes(content)
    try:
        box.load_csv(path)
    except FileUnreadable as exc:
        return _failed("raw", "not_a_table", f"DuckDB could not read the file as a CSV table: {exc}")
    rows = box.execute("SELECT count(*) FROM raw")[0][0]
    if rows == 0:
        return _failed("raw", "no_data_rows", EMPTY_FILE_MESSAGE)
    state["rows"] = rows
    state["header"] = [r[0] for r in box.execute("DESCRIBE raw") if r[0] != "_row"]
    return StageCompleted(stage="raw", rows_in=rows, rows_out=rows,
                          detail={"file_ref": load.file_ref, "columns": state["header"]})


def _curated(plan: LoadPlan, box: Sandbox, state: dict) -> RunResult:
    rows = state["rows"]
    if not plan.columns:
        return _failed("curated", "no_mapped_columns", "The feed has no current mapping, so nothing can be loaded.",
                       rows_in=rows)
    steps_of = {t.source_field.lower(): tuple(t.steps) for t in plan.transformations}
    found, missing, unmapped = match_header(plan.columns, state["header"], steps_of)
    if missing:
        return _failed("curated", "mapped_column_missing",
                       f"{len(missing)} mapped column(s) are not in the file: {', '.join(missing)}",
                       rows_in=rows, missing=missing)
    try:
        box.execute(curated_sql(found))
        uncast = _uncast(box, found)
    except duckdb.Error as exc:  # a transformation the data cannot take (a step applied to a type it cannot read)
        return _failed("curated", "transformation_failed", f"An approved transformation could not run: {exc}",
                       rows_in=rows, error=str(exc).splitlines()[0] if str(exc) else type(exc).__name__)
    if uncast:
        listed = uncast[:FIRST_UNCAST]
        return _failed("curated", "values_do_not_cast",
                       f"{len(uncast)} value(s) do not cast to their element's type; the file is held",
                       rows_in=rows, count=len(uncast),
                       first=[{"row": r, "column": c, "value": v} for r, c, v in listed])
    detail: dict[str, Any] = {"mapped_columns": {f.source_field: f.element_key for f in found},
                              "unmapped_columns": unmapped}
    transformed = [f for f in found if f.steps]
    if transformed:
        detail["transformed_columns"] = [f.source_field for f in transformed]
    duplicates = _duplicates(plan, box, found, rows, detail, state)
    if isinstance(duplicates, FailedRolledBack):
        return duplicates
    state["found"] = found
    state["curated"] = box.execute(curated_rows_sql(found))
    state["transformed"] = bool(transformed)
    state["labels"] = {f.element_key: label for f in found if (label := label_of(f.steps))}
    return StageCompleted(stage="curated", rows_in=rows, rows_out=state["rows"], detail=detail)


def _duplicates(plan: LoadPlan, box: Sandbox, found: list[Found], rows: int, detail: dict[str, Any],
                state: dict) -> FailedRolledBack | None:
    """The feed's duplicate-key policy, after the cast and before the rules. Rows with an empty key column have no
    key and are not duplicates. hold: the load fails. keep_last: the row with the highest `_row` of each duplicated
    key stays, the others are deleted from `curated`, and `state["rows"]` becomes the rows that remain. flag: the
    rows are remembered, and the validated stage flags each as `duplicate_key`. Key columns that are not mapped
    columns of the file are ignored and named in the detail."""
    policy = plan.key_policy
    if policy is None:
        return None
    keys, ignored = key_columns_found(found, policy.key_columns)
    if ignored:
        detail["key_columns_ignored"] = ignored
    if not keys:
        return None
    shared = box.execute(duplicate_probe_sql(keys))
    if not shared:
        return None
    groups: dict[tuple, int] = {}
    for _, *rest in shared:
        groups.setdefault(tuple(rest[:-1]), 0)
    if policy.policy == "hold":
        listed = list(groups)[:FIRST_DUPLICATES]
        first = [{k.element_key: json_value(v) for k, v in zip(keys, key, strict=True)} for key in listed]
        text = "; ".join(" / ".join(str(v) for v in item.values()) for item in first)
        return _failed("curated", "duplicate_keys",
                       f"{len(groups)} key(s) appear more than once ({len(shared)} rows); the file is held. "
                       f"First: {text}", rows_in=rows, count=len(groups), rows=len(shared), first=first)
    if policy.policy == "keep_last":
        dropped = [int(row) for row, *rest in shared if int(row) != int(rest[-1])]
        box.execute(keep_last_sql(keys))
        state["rows"] = rows - len(dropped)
        listed_rows = {"count": len(dropped), "rows": dropped[:MAX_DROPPED_LISTED]}
        if len(dropped) > MAX_DROPPED_LISTED:
            listed_rows["truncated"] = True
        detail["duplicates_dropped"] = listed_rows
    else:  # flag
        state["duplicate_rows"] = sorted(int(row) for row, *_ in shared)
    return None


def _uncast(box: Sandbox, found: list[Found]) -> list[tuple[int, str, str]]:
    """(row, mapped column, value) of every non-empty value that did not cast, by row and then column order."""
    bad = [(row, index, f.source_field, value) for index, f in enumerate(found)
           for row, value in box.execute(uncast_sql(f))]
    return [(row, column, value) for row, _, column, value in sorted(bad, key=lambda b: (b[0], b[1]))]


def unreleased_reference(declared: list[RuleReference], read: dict[str, ReferenceData]) -> str | None:
    """7.32b: the error of a rule one of whose declared references was not read (its first, in the rule's order), else
    None."""
    for ref in declared:
        if not isinstance(read.get(ref.table), ReferenceTable):
            return not_released_text(ref.feed_code)
    return None


def _validated(plan: LoadPlan, box: Sandbox, state: dict) -> RunResult:
    rows = state["rows"]
    for reference in plan.references.values():  # 7.32b: the values code read, before the lock
        if isinstance(reference, ReferenceTable):
            box.load_reference(reference)
    box.lock()  # from here on, nothing reaches a file or the network (phase 4 note 3)
    flags: dict[int, list[str]] = {}
    counts: dict[str, int] = {}
    errors: list[dict[str, str]] = []
    for rule in plan.rules:
        try:
            missing = unreleased_reference(rule.references, plan.references)
            if missing is not None:  # the rule does not run; it is a rule error like any other
                raise RuleFailed(missing)
            flagged = box.run_rule(rule.sql, [ref.table for ref in rule.references])
        except (RuleFailed, RuleRefused) as exc:  # RuleTimedOut is a RuleFailed
            if plan.load.purpose != "scheduled":  # a go-live test load (or a dry run) still fails: never passes go-live
                return _failed("validated", "rule_failed", f"Rule {rule.rule_key} failed: {exc}", rows_in=rows,
                               rule=rule.rule_key, error=str(exc))
            # 7.33b: a scheduled load logs it, runs the other rules and is held by step 15 (rule_errors, 0048)
            errors.append({"rule_key": rule.rule_key, "error": str(exc) or type(exc).__name__,
                           "at": datetime.now(UTC).isoformat()})
            continue
        counts[rule.rule_key] = len(flagged)
        for row in flagged:
            flags.setdefault(row, []).append(rule.rule_key)
    detail: dict[str, Any] = {"rules": counts}
    if errors:
        detail["rule_errors"] = errors
    duplicates = state.get("duplicate_rows", [])
    if duplicates:  # the `flag` policy: recorded exactly as a rule's flagged rows are (and counted in the score)
        counts[DUPLICATE_RULE_KEY] = len(duplicates)
        for row in duplicates:
            flags.setdefault(row, []).append(DUPLICATE_RULE_KEY)
        detail["duplicates_flagged"] = len(duplicates)
    state["flags"] = flags
    return StageCompleted(stage="validated", rows_in=rows, rows_out=rows, detail=detail)


def _standard(state: dict, records: list[StandardRecordDraft], waivers: list[WaiverToRun] | None = None) -> RunResult:
    keys = [f.element_key for f in state["found"]]
    for row in state["curated"]:
        values = {k: json_value(v) for k, v in zip(keys, row[1:], strict=True)}
        flags = sorted(set(state["flags"].get(int(row[0]), [])))
        waived = sorted({w.rule_key for w in waivers or () if w.rule_key in flags
                         and value_pattern(values, w.element_keys) == w.pattern})  # phase 7.14: no model, rule 2
        records.append(StandardRecordDraft(row_number=int(row[0]), values=values,
                                           flags=[f for f in flags if f not in waived], waived=waived))
    detail = dict(PASS_THROUGH_APPLIED if state["transformed"] else PASS_THROUGH)
    if state["labels"]:  # a rename: the product shows the label; the record keeps the element key
        detail["labels"] = dict(state["labels"])
    return StageCompleted(stage="standard", rows_in=state["rows"], rows_out=len(records), detail=detail)


# ---------------------------------------------------------------- record


class AfterLoadRefused(Exception):
    """A step that runs after the engine's write, inside its savepoint (`then`), was refused: the savepoint is
    rolled back and the load fails naming that step (phase 7 plan, assumption 19)."""

    def __init__(self, step: str, text: str):
        super().__init__(f"{step}: {text}")
        self.step = step


def record_load(session: Session, plan: LoadPlan, outcome: LoadOutcome,
                then: Callable[[Session, Load], None] | None = None) -> LoadRun:
    """Lock the feed row, then the load row (phase 6 plan, assumption 36), check the load is still received, and
    write. LoadNotReceived if another run finished it meanwhile: nothing is written.

    `then(session, load)` is the caller's own step (phase 7: certification and the product), called inside the
    savepoint once the load is loaded, so that it commits or fails with the records. The engine imports no step.
    If it raises AfterLoadRefused, or the write fails, the savepoint is rolled back and the load fails."""
    FeedRepository(session).lock(plan.load.feed_id)
    loads = LoadRepository(session)
    if loads.lock(plan.load.id).status != "received":
        raise LoadNotReceived(f"Load {plan.load.id} was finished meanwhile; nothing is written")
    try:
        with session.begin_nested():
            load = _write(session, plan, outcome, then)
    except Exception as exc:
        if outcome.failed is not None:
            raise  # a failed outcome has little to write; a failure here is not an expected case
        outcome = _write_failed(outcome, exc)
        load = _write(session, plan, outcome, None)
    return LoadRun(load=load, stages=outcome.stages)


def _write(session: Session, plan: LoadPlan, outcome: LoadOutcome,
           then: Callable[[Session, Load], None] | None) -> Load:
    loads = LoadRepository(session)
    loads.record_stages(plan.load.id, [_stage_row(result, outcome.timings) for result in outcome.stages])
    failed = outcome.failed
    if failed is None:
        StandardRecordRepository(session).add_many(load_id=plan.load.id, feed_id=plan.load.feed_id,
                                                   records=outcome.records)
        errors = next((s.detail.get("rule_errors", []) for s in outcome.stages if s.stage == "validated"), [])
        if errors:  # 7.33b: written while the load is received, with its records (rolled back with them)
            RuleErrorRepository(session).add_many(feed_id=plan.load.feed_id, load_id=plan.load.id, errors=errors)
        loaded = loads.finish(plan.load.id, status="loaded")
        if then is None:
            return loaded
        then(session, loaded)
        return loads.get(plan.load.id)  # released or held by then
    return loads.finish(plan.load.id, status="failed_rolled_back", failed_stage=failed.stage,
                        failure=failed.detail.get("message") or failed.reason)


def _write_failed(outcome: LoadOutcome, exc: Exception) -> LoadOutcome:
    """The write of a loaded file failed: the completed stages stand, the standard stage failed, no records."""
    completed = [r for r in outcome.stages if r.stage != "standard"]
    now = datetime.now(UTC)
    standard = outcome.stages[-1]
    if isinstance(exc, AfterLoadRefused):
        failed = _failed("standard", f"{exc.step}_refused", str(exc), rows_in=standard.rows_in)
    else:
        failed = _failed("standard", f"records_not_written: {exc}", f"The records could not be written: {exc}",
                         rows_in=standard.rows_in)
    timings = {**outcome.timings, "standard": (outcome.timings.get("standard", (now, now))[0], now)}
    return LoadOutcome(stages=[*completed, failed], records=[], timings=timings)


def _stage_row(result: RunResult, timings: dict[str, tuple[datetime, datetime]]) -> LoadStageDraft:
    started, finished = timings[result.stage]
    return LoadStageDraft(
        stage=result.stage, outcome=result.outcome, rows_in=result.rows_in,
        rows_out=result.rows_out if isinstance(result, StageCompleted) else 0, detail=result.detail,
        started_at=started, finished_at=finished)


__all__ = ["AfterLoadRefused", "FailedRolledBack", "LoadOutcome", "LoadPlan", "LoadRun", "RunResult", "StageCompleted", "execute_load",
           "plan_load", "record_load", "STAGES"]
