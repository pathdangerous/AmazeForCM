"""The evidence of a defect's source (phase 7.25, T2; plan docs/plans/phase-7.25.md, assumptions 2, 10 and 15). Read only, no model.

evidence_of() turns a source kind and ref (the identity of a defect) into what the tables hold about it now: the feed, the rule
and element it concerns, the 7.23 change that judges its default severity, and the evidence that is copied into the defect's
first event. A source the tables do not hold is a `SourceMissing` with the reason, never a bare error. The refs:

    exception_group    <feed id>|<rule key>|<pattern>            held load groups (Exception manager)
    provider_referral  <feed id>|<rule key>|<pattern>            the latest resolution is a referral
    recurring_pattern  <feed id>|<rule key>|<dimension>|<value>  7.15 patterns
    rule_failure       <feed id>|<rule key>                      the rule flagged the newest loads in a row
    drift_finding      <feed id>|<finding>|<column or rule key>  the feed's latest drifted delivery
    held_load, failed_load, pipeline_run   the id of the load or run
    delivery           <feed id>|<due instant, ISO>              a missing or late delivery
    manual             manual|<uuid>                             made at raise time (core/steps/defects.py)
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Any
from uuid import UUID

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from core.repositories.errors import FeedNotFound
from core.repositories.feeds import FeedRepository
from core.repositories.tables import FeedGoLiveRow, LoadCertificationRow, LoadRow, PipelineRunRow
from core.steps.deliveries import DeliveriesShown, deliveries_for_feed
from core.steps.drift import drift_of_feed
from core.steps.exception_manager import managed_groups
from core.steps.impact import current_mapping
from core.steps.impact_of import (
    Change,
    ColumnAdded,
    ColumnRemoved,
    ColumnTypeChanged,
    DeliveryLate,
    DeliveryMissing,
    LoadHeld,
)
from core.steps.patterns import find_patterns, referred_groups
from ports.config import Settings

RULE_FAILURE_RUN = 3  # a rule failing this many loads in a row is suggested (T4); raising needs only one
MISSED_MIN, MISSED_DAYS = 2, 7  # a feed missing this many deliveries in this many days is suggested (T4)


@dataclass(frozen=True)
class Evidence:
    source_kind: str
    source_ref: str  # canonical: the same source always has the same ref
    feed_id: UUID | None
    rule_key: str | None
    element_key: str | None
    change: Change | None  # what impact_of() judges for the default severity; None: nothing to judge
    data: dict[str, Any]


@dataclass(frozen=True)
class SourceMissing:
    reason: str


@dataclass(frozen=True)
class FailingLoad:
    load_id: UUID
    received_on: date
    flagged_rows: int


def _parts(ref: str, n: int) -> list[str] | None:
    parts = ref.split("|", n - 1)
    return parts if len(parts) == n and all(p.strip() for p in parts) else None


def _uuid(text: str) -> UUID | None:
    try:
        return UUID(text)
    except ValueError:
        return None


def _feed(session: Session, text: str):
    feed_id = _uuid(text)
    if feed_id is None:
        return None
    try:
        return FeedRepository(session).get(feed_id)
    except FeedNotFound:
        return None


def _bad_ref(kind: str) -> SourceMissing:
    shapes = {"exception_group": "<feed id>|<rule key>|<pattern>", "provider_referral": "<feed id>|<rule key>|<pattern>",
              "recurring_pattern": "<feed id>|<rule key>|<dimension>|<value>", "rule_failure": "<feed id>|<rule key>",
              "drift_finding": "<feed id>|<finding>|<column>", "delivery": "<feed id>|<due instant>"}
    return SourceMissing(f"A {kind.replace('_', ' ')} source is named {shapes.get(kind, 'by an id')}; that is not one, or "
                         "the feed or item does not exist.")


# ---------------------------------------------------------------- loads in a row (shared with the suggestions, T4)


CERTIFIED = text("""
SELECT l.id, l.received_at, c.rule_counts, c.waived_counts FROM loads l JOIN load_certifications c ON c.load_id = l.id
 WHERE l.feed_id = :feed AND l.purpose = 'scheduled' AND l.status IN ('loaded', 'released', 'held')
   AND l.rerun_of_load_id IS NULL AND l.received_at > :since AND l.received_at <= :until
 ORDER BY l.received_at, l.id
""")


def flagged_after_waivers(rule_counts: dict[str, int], waived_counts: dict[str, int], rule: str) -> int:
    """The rows a rule still fails in one certified load: the flagged rows less the ones a person waived (7.14)."""
    return max(0, int(rule_counts.get(rule, 0)) - int(waived_counts.get(rule, 0)))


def rule_failure_runs(session: Session, feed_id: UUID, *, as_of: datetime, window_days: int) -> dict[str, list[FailingLoad]]:
    """For each rule that still fails a row (after waivers) in the feed's newest certified scheduled load (loaded, released or
    held, never a rerun): the loads it failed in a row, newest first. A rule that did not fail the newest load has no run."""
    loads = session.execute(CERTIFIED, {"feed": feed_id, "since": as_of - timedelta(days=window_days), "until": as_of}).all()
    newest_first = list(reversed(loads))
    runs: dict[str, list[FailingLoad]] = {}
    for rule in sorted({rule for load in loads for rule in load.rule_counts}):
        run: list[FailingLoad] = []
        for load in newest_first:
            flagged = flagged_after_waivers(load.rule_counts, load.waived_counts, rule)
            if not flagged:
                break
            run.append(FailingLoad(load_id=load.id, received_on=load.received_at.astimezone(UTC).date(), flagged_rows=flagged))
        if run:
            runs[rule] = run
    return runs


# ---------------------------------------------------------------- one builder per source kind


def _exception_group(session: Session, ref: str, settings: Settings, now: datetime) -> Evidence | SourceMissing:
    parts = _parts(ref, 3)
    feed = _feed(session, parts[0]) if parts else None
    if feed is None:
        return _bad_ref("exception_group")
    rule, pattern = parts[1], parts[2]
    found = [g for g in managed_groups(session, now=now) if g.feed_id == feed.id and g.rule_key == rule and g.pattern == pattern]
    if not found:
        return SourceMissing("No held load of this feed has an exception group for that rule and pattern now.")
    g = max(found, key=lambda x: (x.received_at, str(x.load_id)))
    data = {"load_id": str(g.load_id), "received_at": g.received_at.isoformat(), "code_version": g.load_version,
            "rule_key": g.rule_key, "description": g.description, "elements": g.elements, "pattern": g.pattern,
            "rows_flagged": g.rows_flagged, "samples": [s.model_dump(mode="json") for s in g.samples],
            "group_state": g.group_state, "status": g.status, "first_seen": g.first_seen.isoformat(), "age_days": g.age_days}
    return Evidence("exception_group", ref, feed.id, g.rule_key, g.elements[0] if g.elements else None, LoadHeld(), data)


def _provider_referral(session: Session, ref: str, settings: Settings, now: datetime) -> Evidence | SourceMissing:
    parts = _parts(ref, 3)
    feed = _feed(session, parts[0]) if parts else None
    if feed is None:
        return _bad_ref("provider_referral")
    found = [g for g in referred_groups(session, feed_ids=[feed.id]) if (g.rule_key, g.pattern) == (parts[1], parts[2])]
    if not found:
        return SourceMissing("That group is not referred to the provider now (it was never referred, or a waiver ended it).")
    return Evidence("provider_referral", ref, feed.id, parts[1], None, LoadHeld(), found[0].model_dump(mode="json"))


def _recurring_pattern(session: Session, ref: str, settings: Settings, now: datetime) -> Evidence | SourceMissing:
    parts = _parts(ref, 4)
    feed = _feed(session, parts[0]) if parts else None
    if feed is None:
        return _bad_ref("recurring_pattern")
    _, rule, dimension, value = parts
    found = [p for p in find_patterns(session, feed_ids=[feed.id], as_of=now, window_days=settings.pattern_window_days,
                                      min_loads=settings.pattern_min_loads)
             if (p.rule_key, p.dimension, p.value) == (rule, dimension, value)]
    if not found:
        return SourceMissing("That rule does not fail on that weekday, day or date often enough to be a pattern now.")
    p = found[0]
    data = {"dimension": p.dimension, "value": p.value, "rule_key": p.rule_key, "failing_loads": p.failing_loads,
            "loads_in_window": p.loads_in_window, "window_days": settings.pattern_window_days,
            "dates": [e.model_dump(mode="json") for e in p.evidence]}
    return Evidence("recurring_pattern", ref, feed.id, rule, None, LoadHeld(), data)


def _rule_failure(session: Session, ref: str, settings: Settings, now: datetime) -> Evidence | SourceMissing:
    parts = _parts(ref, 2)
    feed = _feed(session, parts[0]) if parts else None
    if feed is None:
        return _bad_ref("rule_failure")
    run = rule_failure_runs(session, feed.id, as_of=now, window_days=settings.pattern_window_days).get(parts[1])
    if not run:
        return SourceMissing("That rule did not flag a row in the feed's newest load.")
    data = {"rule_key": parts[1], "consecutive_loads": len(run),
            "loads": [{"load_id": str(r.load_id), "received_on": r.received_on.isoformat(), "flagged_rows": r.flagged_rows}
                      for r in run]}
    return Evidence("rule_failure", ref, feed.id, parts[1], None, LoadHeld(), data)


def _drift_finding(session: Session, ref: str, settings: Settings, now: datetime) -> Evidence | SourceMissing:
    parts = _parts(ref, 3)
    feed = _feed(session, parts[0]) if parts else None
    if feed is None:
        return _bad_ref("drift_finding")
    _, finding, column = parts
    view = drift_of_feed(session, feed.id)
    report, change, extra, rule = view.report, None, {}, None
    if finding == "new_column" and column in report.new_columns:
        change = ColumnAdded(column=column)
    elif finding == "missing_column" and column in report.missing_columns:
        change = ColumnRemoved(column=column)
    elif finding == "type_change" and (t := next((t for t in report.type_changes if t.column == column), None)):
        change, extra = ColumnTypeChanged(column=column, was=t.was, now=t.now), {"was": t.was, "now": t.now}
    elif finding == "rule_rate_rise" and (r := next((r for r in report.rule_rises if r.rule_key == column), None)):
        change, extra, rule = LoadHeld(), {"was": r.was, "now": r.now}, column
    if change is None:
        return SourceMissing("The feed's latest drifted delivery does not hold that finding.")
    element = None if rule else current_mapping(session, feed.id).get(column.lower())
    data = {"load_id": str(view.load_id), "finding": finding, "column": column, **extra}
    return Evidence("drift_finding", ref, feed.id, rule, element, change, data)


def _load_data(session: Session, load: LoadRow) -> dict[str, Any]:
    certification = session.scalar(select(LoadCertificationRow).where(LoadCertificationRow.load_id == load.id))
    version = session.scalar(select(FeedGoLiveRow.version).where(FeedGoLiveRow.id == load.go_live_id)) if load.go_live_id else None
    data: dict[str, Any] = {
        "load_id": str(load.id), "status": load.status, "purpose": load.purpose, "received_at": load.received_at.isoformat(),
        "finished_at": load.finished_at.isoformat() if load.finished_at else None, "failed_stage": load.failed_stage,
        "failure": load.failure, "arrival_outcome": load.arrival_outcome, "arrival_detail": load.arrival_detail,
        "code_version": version, "rerun_of_load_id": str(load.rerun_of_load_id) if load.rerun_of_load_id else None}
    if certification is not None:
        data |= {"rows": certification.rows, "flagged_rows": certification.flagged_rows,
                 "trust_score": float(certification.trust_score), "threshold": float(certification.threshold),
                 "certification": certification.outcome, "rule_counts": certification.rule_counts}
    return data


def _load(kind: str, status: str):
    def build(session: Session, ref: str, settings: Settings, now: datetime) -> Evidence | SourceMissing:
        load_id = _uuid(ref)
        load = session.get(LoadRow, load_id) if load_id else None
        if load is None:
            return SourceMissing("No load has that id.")
        if load.status != status:
            return SourceMissing(f"That load is {load.status}; a {kind.replace('_', ' ')} source needs a load that is {status}.")
        return Evidence(kind, ref, load.feed_id, None, None, LoadHeld(), _load_data(session, load))

    return build


def _pipeline_run(session: Session, ref: str, settings: Settings, now: datetime) -> Evidence | SourceMissing:
    run_id = _uuid(ref)
    run = session.get(PipelineRunRow, run_id) if run_id else None
    if run is None:
        return SourceMissing("No pipeline run has that id.")
    if run.outcome == "passed":
        return SourceMissing("That pipeline run passed; only a run that failed is a defect.")
    data = {"run_id": str(run.id), "outcome": run.outcome, "stages": run.stages, "code_sha256": run.code_sha256,
            "commit_hash": run.commit_hash, "run_by": run.run_by, "ran_at": run.created_at.isoformat()}
    return Evidence("pipeline_run", ref, run.feed_id, None, None, None, data)


def missed_deliveries(session: Session, feed_id: UUID, now: datetime) -> list[Any]:
    """The expected deliveries of the last MISSED_DAYS days that never came, oldest first (empty for a feed with no recurring schedule)."""
    shown = deliveries_for_feed(session, feed_id, window="all", now=now)
    if not isinstance(shown, DeliveriesShown):
        return []
    since = now - timedelta(days=MISSED_DAYS)
    return [r for r in shown.rows if r.status == "missing" and since < r.due_at <= now]


def _missed_deliveries(session: Session, feed_id: UUID, now: datetime) -> Evidence | SourceMissing:
    missed = missed_deliveries(session, feed_id, now)
    if not missed:
        return SourceMissing(f"The feed missed no delivery in the last {MISSED_DAYS} days.")
    data = {"status": "missing", "count": len(missed), "window_days": MISSED_DAYS,
            "missed": [{"due_at": r.due_at.astimezone(UTC).isoformat(), "schedule_version": r.schedule_version} for r in missed]}
    return Evidence("delivery", f"{feed_id}|missed", feed_id, None, None, DeliveryMissing(), data)


def _delivery(session: Session, ref: str, settings: Settings, now: datetime) -> Evidence | SourceMissing:
    parts = _parts(ref, 2)
    feed = _feed(session, parts[0]) if parts else None
    try:
        due = datetime.fromisoformat(parts[1]).astimezone(UTC) if parts else None
    except ValueError:
        due = None
    if feed is not None and parts and parts[1].strip() == "missed":  # several missed deliveries of the last week, as one source
        return _missed_deliveries(session, feed.id, now)
    if feed is None or due is None:
        return _bad_ref("delivery")
    shown = deliveries_for_feed(session, feed.id, window="all", now=now)
    row = next((r for r in shown.rows if r.due_at == due), None) if isinstance(shown, DeliveriesShown) else None
    if row is None:
        return SourceMissing("The feed expected no delivery at that time.")
    if row.status not in ("missing", "late"):
        return SourceMissing(f"That delivery was {row.status.replace('_', ' ')}; only a missing or a late one is a defect.")
    data = {"due_at": due.isoformat(), "schedule_version": row.schedule_version, "grace_minutes": row.grace_minutes,
            "status": row.status, "late_minutes": row.late_minutes, "load_id": str(row.load_id) if row.load_id else None,
            "received_at": row.received_at.isoformat() if row.received_at else None}
    change = DeliveryMissing() if row.status == "missing" else DeliveryLate()
    return Evidence("delivery", f"{feed.id}|{due.isoformat()}", feed.id, None, None, change, data)


BUILDERS = {"exception_group": _exception_group, "provider_referral": _provider_referral,
            "recurring_pattern": _recurring_pattern, "rule_failure": _rule_failure, "drift_finding": _drift_finding,
            "held_load": _load("held_load", "held"), "failed_load": _load("failed_load", "failed_rolled_back"),
            "pipeline_run": _pipeline_run, "delivery": _delivery}


def evidence_of(session: Session, source_kind: str, source_ref: str, *, settings: Settings,
                now: datetime | None = None) -> Evidence | SourceMissing:
    """Read only. `manual` has no source in the tables: core/steps/defects.py makes its evidence."""
    builder = BUILDERS.get(source_kind)
    if builder is None:
        return SourceMissing(f"A {source_kind.replace('_', ' ')} defect is not made from a source in the tables.")
    return builder(session, source_ref.strip(), settings, now or datetime.now(UTC))
