"""What the Defects page reads (phase 7.25, T5; plan docs/plans/phase-7.25.md, assumptions 12, 16, 17 and 18). Read only, no model.

list_defects()        the list with its filters, the counts of every defect, the SLA and, for each row shown, whether it is overdue,
                      whether a fixed defect has "next load passed", and whether a closed one has recurred. defects_found | no_defects.
defect_detail()       one defect: the evidence and description from its first event, the timeline, the moves open to it.
open_defect_counts()  the open defects by severity (and how many are overdue), for one feed or all: Monitoring, the overview, the
                      reports read it.

SLA (assumption 12): due = raised + the days of the CURRENT severity; overdue = open and after due. Next load passed (16): for a fixed
defect, the first released scheduled load of its feed received after it was raised (or last reopened) in which its rule still
fails no row after waivers (any load when it has no rule). Recurred (17): after a defect is closed, its source shows again.
# shortcut: the page filters in Python over every defect and reads each shown row's load facts one by one; upgrade to SQL
# filters and one query for the helper and the recurrence past a few thousand defects.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from typing import Annotated, Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import text
from sqlalchemy.orm import Session

from core.domain.defect import DEFECT_SEVERITIES, OPEN_STATUSES, STATUSES, Defect, DefectEvent, allowed_moves
from core.domain.report import DefectNumbers
from core.repositories.defects import DefectRepository
from core.repositories.errors import DefectNotFound
from core.repositories.feeds import FeedRepository
from core.steps.defect_sources import flagged_after_waivers
from core.steps.defects import DefectNotFoundResult
from core.steps.result import StepResult
from ports.config import Settings

PAGE_SIZE = 25
RULE_KINDS = ("exception_group", "provider_referral", "recurring_pattern", "rule_failure")  # a rule key says it recurred
SLA_FIELDS = {"critical": "defect_sla_days_critical", "high": "defect_sla_days_high", "medium": "defect_sla_days_medium",
              "low": "defect_sla_days_low"}


def sla_days(settings: Settings) -> dict[str, int]:
    return {severity: int(getattr(settings, field)) for severity, field in SLA_FIELDS.items()}


class NextLoad(BaseModel):
    model_config = ConfigDict(frozen=True)

    load_id: UUID
    received_at: datetime
    trust_score: float | None


class DefectRow(Defect):
    due_at: datetime
    overdue: bool
    age_days: int
    recurred: bool  # a closed defect whose source showed again
    next_load_passed: NextLoad | None  # a fixed defect: the load that passed its rule


class OpenCounts(BaseModel):
    model_config = ConfigDict(frozen=True)

    by_severity: dict[str, int]
    total: int
    overdue: int


class Counts(BaseModel):
    model_config = ConfigDict(frozen=True)

    by_status: dict[str, int]  # every defect, every status
    by_severity: dict[str, int]  # the active ones
    active: int
    overdue: int


class DefectsFound(StepResult):
    outcome: Literal["defects_found"] = "defects_found"
    page: int
    page_size: int
    total: int  # the rows the filters keep, all pages
    as_of: datetime
    sla_days: dict[str, int]
    defects: list[DefectRow]
    counts: Counts


class NoDefects(StepResult):
    outcome: Literal["no_defects"] = "no_defects"
    reason: Literal["no_defects_raised", "nothing_matches_the_filters"]
    sla_days: dict[str, int]
    counts: Counts


DefectsResult = Annotated[DefectsFound | NoDefects, Field(discriminator="outcome")]


class TimelineEvent(DefectEvent):
    related_number: str | None


class DefectFound(StepResult):
    outcome: Literal["defect_found"] = "defect_found"
    defect: DefectRow
    description: str
    evidence: dict[str, Any]
    events: list[TimelineEvent]
    allowed_moves: list[str]
    duplicate_of: str | None  # the number, when this defect is a duplicate
    sla_days: dict[str, int]


DetailResult = Annotated[DefectFound | DefectNotFoundResult, Field(discriminator="outcome")]


# ---------------------------------------------------------------- the two facts that come from loads


def _since(events: list[DefectEvent]) -> datetime:
    """When the defect was raised, or last reopened: the loads after it are the ones a fix is judged by."""
    return max(e.created_at for e in events if e.event in ("raised", "reopened"))


def next_load_passed(session: Session, defect: Defect, events: list[DefectEvent]) -> NextLoad | None:
    if defect.status != "fixed" or defect.feed_id is None:
        return None
    rows = session.execute(text(
        "SELECT l.id, l.received_at, c.trust_score, c.rule_counts, c.waived_counts FROM loads l "
        "JOIN load_certifications c ON c.load_id = l.id WHERE l.feed_id = :feed AND l.purpose = 'scheduled' "
        "AND l.status = 'released' AND l.received_at > :since ORDER BY l.received_at, l.id"),
        {"feed": defect.feed_id, "since": _since(events)}).all()
    for row in rows:
        if defect.rule_key is None or flagged_after_waivers(row.rule_counts, row.waived_counts, defect.rule_key) == 0:
            return NextLoad(load_id=row.id, received_at=row.received_at, trust_score=float(row.trust_score))
    return None


def _drift_holds(detail: dict[str, Any] | None, finding: str, column: str) -> bool:
    drift = (detail or {}).get("drift") or {}
    if finding == "new_column":
        return column in drift.get("new_columns", [])
    if finding == "missing_column":
        return column in drift.get("missing_columns", [])
    if finding == "type_change":
        return column in [t.get("column") for t in drift.get("type_changes", [])]
    return False


def recurred(session: Session, defect: Defect) -> bool:
    """A closed defect whose source showed again after it was closed (assumption 17). A manual defect never recurs."""
    if defect.status != "closed" or defect.closed_at is None or defect.feed_id is None:
        return False
    params: dict[str, Any] = {"feed": defect.feed_id, "since": defect.closed_at}
    kind = defect.source_kind
    if kind in RULE_KINDS and defect.rule_key:
        rows = session.execute(text(
            "SELECT c.rule_counts, c.waived_counts FROM loads l JOIN load_certifications c ON c.load_id = l.id "
            "WHERE l.feed_id = :feed AND l.purpose = 'scheduled' AND l.status IN ('loaded', 'released', 'held') "
            "AND l.rerun_of_load_id IS NULL AND l.received_at > :since"), params).all()
        return any(flagged_after_waivers(r.rule_counts, r.waived_counts, defect.rule_key) > 0 for r in rows)
    if kind in ("held_load", "failed_load"):
        status = "held" if kind == "held_load" else "failed_rolled_back"
        return bool(session.execute(text(
            "SELECT 1 FROM loads WHERE feed_id = :feed AND purpose = 'scheduled' AND status = :status "
            "AND rerun_of_load_id IS NULL AND received_at > :since LIMIT 1"), {**params, "status": status}).first())
    if kind == "delivery":
        return bool(session.execute(text("SELECT 1 FROM delivery_alerts WHERE feed_id = :feed AND created_at > :since LIMIT 1"),
                                    params).first())
    if kind == "pipeline_run":
        return bool(session.execute(text("SELECT 1 FROM pipeline_runs WHERE feed_id = :feed AND outcome <> 'passed' "
                                         "AND created_at > :since LIMIT 1"), params).first())
    if kind == "drift_finding":
        parts = defect.source_ref.split("|", 2)
        if len(parts) != 3:
            return False
        details = session.execute(text(
            "SELECT arrival_detail FROM loads WHERE feed_id = :feed AND purpose = 'scheduled' AND received_at > :since "
            "AND arrival_detail ? 'drift'"), params).scalars().all()
        return any(_drift_holds(d if isinstance(d, dict) else json.loads(d), parts[1], parts[2]) for d in details)
    return False


# ---------------------------------------------------------------- rows, counts, the list


def _due(defect: Defect, days: dict[str, int]) -> datetime:
    return defect.created_at + timedelta(days=days[defect.severity])


def _row(session: Session, defect: Defect, events: list[DefectEvent], days: dict[str, int], now: datetime) -> DefectRow:
    due = _due(defect, days)
    return DefectRow(**defect.model_dump(), due_at=due, overdue=defect.status in OPEN_STATUSES and now > due,
                     age_days=max(0, (now - defect.created_at).days), recurred=recurred(session, defect),
                     next_load_passed=next_load_passed(session, defect, events))


NO_DEFECTS = OpenCounts(by_severity={s: 0 for s in DEFECT_SEVERITIES}, total=0, overdue=0)


def open_defect_counts(session: Session, *, settings: Settings, feed_id: UUID | None = None,
                       now: datetime | None = None) -> OpenCounts:
    """The open defects by severity and how many are overdue: all of them, or one feed's."""
    everything, by_feed = open_counts_by_feed(session, settings=settings, now=now)
    return everything if feed_id is None else by_feed.get(feed_id, NO_DEFECTS)



def open_counts_by_feed(session: Session, *, settings: Settings, now: datetime | None = None) -> tuple[OpenCounts, dict[UUID, OpenCounts]]:
    """(all open defects, the open defects of each feed that has any): one read, for Monitoring and the overview. A defect with no
    feed is in the first only."""
    now = now or datetime.now(UTC)
    days = sla_days(settings)
    active = [d for d in DefectRepository(session).list_all() if d.status in OPEN_STATUSES]

    def counts(items: list[Defect]) -> OpenCounts:
        return OpenCounts(by_severity={s: sum(1 for d in items if d.severity == s) for s in DEFECT_SEVERITIES}, total=len(items),
                          overdue=sum(1 for d in items if now > _due(d, days)))

    return counts(active), {fid: counts([d for d in active if d.feed_id == fid]) for fid in {d.feed_id for d in active if d.feed_id}}


def defect_numbers(session: Session, *, subject_id: str, role: str, feed_ids: list[UUID], start: datetime, end: datetime,
                   settings: Settings) -> DefectNumbers:
    """A report's defect figures for [start, end) (assumption 19): raised and closed in the period, and the ones open (and overdue,
    by the severity they had then) at its end. A data steward's report covers every defect; a data owner's, the defects of their
    feeds and the ones they own. Replayed from the events: nothing is stored."""
    repo = DefectRepository(session)
    mine = set(feed_ids)
    scope = [d for d in repo.list_all() if role in ("data_steward", "exception_manager") or d.owner == subject_id or d.feed_id in mine]
    events = repo.events_of([d.id for d in scope])
    days = sla_days(settings)
    raised = closed = open_end = overdue_end = 0
    by_severity = {s: 0 for s in DEFECT_SEVERITIES}
    for d in scope:
        evs = events.get(d.id, [])
        raised += any(e.event == "raised" and start <= e.created_at < end for e in evs)
        closed += sum(1 for e in evs if e.event == "status" and e.to_value == "closed" and start <= e.created_at < end)
        before = [e for e in evs if e.created_at < end]
        status = next((e.to_value for e in reversed(before) if e.event in ("raised", "status", "reopened")), None)
        if status not in OPEN_STATUSES:
            continue
        initial = next((e.from_value for e in evs if e.event == "severity"), d.severity)  # the severity it was raised with
        severity = next((e.to_value for e in reversed(before) if e.event == "severity"), initial)
        open_end += 1
        by_severity[severity] += 1
        overdue_end += end > d.created_at + timedelta(days=days[severity])
    return DefectNumbers(raised=raised, closed=closed, open_at_end=open_end, overdue_at_end=overdue_end, by_severity=by_severity)


def _counts(everything: list[Defect], settings: Settings, now: datetime) -> Counts:
    days = sla_days(settings)
    active = [d for d in everything if d.status in OPEN_STATUSES]
    return Counts(by_status={s: sum(1 for d in everything if d.status == s) for s in STATUSES},
                  by_severity={s: sum(1 for d in active if d.severity == s) for s in DEFECT_SEVERITIES}, active=len(active),
                  overdue=sum(1 for d in active if now > _due(d, days)))


def list_defects(session: Session, *, settings: Settings, status: str | None = None, severity: str | None = None,
                 feed: str | None = None, assignee: str | None = None, source: str | None = None, age: int | None = None,
                 page: int = 1, now: datetime | None = None) -> DefectsResult:
    """Read only. `status` is one status or `active` (every status that is not terminal); `feed` an id or a code; `source` a source
    kind; `age` whole days since it was raised (more than). Newest first, 25 to a page."""
    now = now or datetime.now(UTC)
    days = sla_days(settings)
    repo = DefectRepository(session)
    everything = repo.list_all()
    counts = _counts(everything, settings, now)
    if not everything:
        return NoDefects(reason="no_defects_raised", sla_days=days, counts=counts)
    feed_id = _feed_id(session, feed)
    kept = [d for d in everything
            if (status is None or (d.status in OPEN_STATUSES if status == "active" else d.status == status))
            and (severity is None or d.severity == severity)
            and (feed is None or (feed_id is not None and d.feed_id == feed_id) or d.feed_code == feed)
            and (assignee is None or d.assignee == assignee) and (source is None or d.source_kind == source)
            and (age is None or (now - d.created_at).days > age)]
    start = (max(1, page) - 1) * PAGE_SIZE
    visible = kept[start:start + PAGE_SIZE]
    if not visible:
        return NoDefects(reason="nothing_matches_the_filters", sla_days=days, counts=counts)
    events = repo.events_of([d.id for d in visible])
    return DefectsFound(page=max(1, page), page_size=PAGE_SIZE, total=len(kept), as_of=now, sla_days=days, counts=counts,
                        defects=[_row(session, d, events.get(d.id, []), days, now) for d in visible])


def _feed_id(session: Session, feed: str | None) -> UUID | None:
    if feed is None:
        return None
    try:
        return UUID(feed)
    except ValueError:
        return None


# ---------------------------------------------------------------- one defect


def defect_detail(session: Session, defect_id: UUID, *, settings: Settings, now: datetime | None = None) -> DetailResult:
    now = now or datetime.now(UTC)
    repo = DefectRepository(session)
    try:
        defect = repo.get(defect_id)
    except DefectNotFound:
        return DefectNotFoundResult(ref=str(defect_id))
    events = repo.events(defect.id)
    related = {e.related_defect_id for e in events if e.related_defect_id}
    numbers = {i: repo.get(i).number for i in related}
    first = events[0].detail if events else {}
    duplicate = next((numbers[e.related_defect_id] for e in reversed(events)
                      if e.event == "status" and e.to_value == "duplicate" and e.related_defect_id), None)
    days = sla_days(settings)
    return DefectFound(
        defect=_row(session, defect, events, days, now), description=str(first.get("description", "")),
        evidence=dict(first.get("evidence", {})), allowed_moves=allowed_moves(defect.status), duplicate_of=duplicate,
        events=[TimelineEvent(**e.model_dump(), related_number=numbers.get(e.related_defect_id)) for e in events], sla_days=days)
