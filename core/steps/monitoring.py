"""Monitoring: one row per registered feed, for one day (phase 7.24, T3; plan docs/plans/phase-7.24.md, assumptions 14 to 22).

Read only, no model call, no clock of its own (`now` is a parameter), nothing written. Every figure is read from a table that
exists: the schedule and the expected deliveries (core/steps/deliveries.py, 7.21), the loads and their certifications, the
exception groups (core/steps/exception_manager.py, 7.24 T1), the latest delivery's drift (core/steps/drift.py), the pipeline
runs (7.17) and the consumers (7.23). The severity of a row is code, one function, `severity_of()`:

    red     the delivery is missing, or the latest scheduled load is held (a breaking structure change is one such hold)
    amber   (when not red) the delivery is late, or exception groups are open, or the last pipeline run did not pass, or
            (phase 7.31) an SLA running_long breach is open, or (phase 7.32a) a dependency wait is open ("Waiting for <codes>")
    green   everything else
Phase 7.31: every open SLA breach is also a reason line, "SLA <event> open at level <n>", which colours nothing.

A past day is read as of the end of that day wherever the tables allow it: the deliveries, the loads received, the held loads
and whether a rerun had released them, the pipeline runs. A fix or a drift decision cannot be un-decided from the tables, so
those are as they stand now; the answer says so (`history_note`).

# shortcut: one exception walk and one deliveries read per feed on every call, so the cost grows with the feeds and their held
# loads (a handful in the PoC); upgrade to one SQL pass if the registered feeds run to hundreds.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, date, datetime, time, timedelta
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from core.repositories.dependencies import DependencyRepository
from core.repositories.feed_registrations import FeedRegistrationRepository
from core.repositories.feeds import FeedRepository
from core.repositories.products import ProductRepository
from core.repositories.rule_errors import RuleErrorRepository
from core.repositories.tables import DeliveryAlertRow, FeedRow, ImpactRecordRow, LoadCertificationRow, LoadRow, PipelineRunRow
from core.steps.defect_page import NO_DEFECTS, OpenCounts, open_counts_by_feed
from core.steps.dependencies import wait_names
from core.steps.deliveries import DeliveriesShown, OneTimeShown, deliveries_for_feed
from core.steps.drift import drift_of_feed
from core.steps.exception_manager import Lineage, managed_groups
from core.steps.impact import consumers_of_feed
from core.steps.on_call import OnCallItem, on_call_items
from core.steps.result import StepResult
from core.steps.sla import open_breaches
from ports.config import Settings

DeliveryDay = Literal["on_time", "late", "missing", "awaited", "unexpected", "not_due", "not_scheduled", "one_time"]
Severity = Literal["red", "amber", "green"]
OPEN_STATES = ("open", "fix_pending", "waiting_for_owner", "referred")  # a group's own state, before reruns (7.14)
ALERTS_SHOWN = 20
_DUPLICATES_OF_OTHER_ALERTS = ("load_held", "delivery_missing")  # the same events as the delivery alerts and the held loads
_SEVERITY_ORDER = {"red": 0, "amber": 1, "green": 2}
HISTORY_NOTE = ("Deliveries, loads, held loads and pipeline runs are as they were at the end of this day; fix decisions, "
                "drift findings and open defects are shown as they stand now.")


def severity_of(delivery: DeliveryDay, *, late_minutes: int | None, latest_held: bool, breaking_drift: bool, open_groups: int,
                pipeline_failed: bool, running_long: bool = False,
                sla_open: Sequence[str] = (), rule_error: bool = False,
                waiting_for: Sequence[str] = ()) -> tuple[Severity, list[str]]:
    """The one place the colour of a row is decided (assumption 20). The reasons are in words, red ones first. Phase 7.31: an
    open running_long breach is amber ("Running long"); each open SLA breach is a reason line after the others, and colours
    nothing. Phase 7.39: `sla_open` holds the lines themselves (Breach.line: the event, level, impact and teams on call)."""
    red, amber = [], []
    if running_long:
        amber.append("Running long")
    if delivery == "missing":
        red.append("Delivery missing")
    if latest_held:  # 7.33b: a rule that could not run is named apart
        red.append("Breaking structure change: load held" if breaking_drift else "Held: rule error" if rule_error
                   else "Latest load held")
    if delivery == "late":
        amber.append(f"Delivery late by {late_minutes} minutes" if late_minutes is not None else "Delivery late")
    if open_groups:
        amber.append(f"{open_groups} open exception group{'' if open_groups == 1 else 's'}")
    if pipeline_failed:
        amber.append("Last pipeline run failed")
    if waiting_for:  # phase 7.32a: an open dependency wait
        amber.append(f"Waiting for {', '.join(waiting_for)}")
    return ("red" if red else "amber" if amber else "green"), [*red, *amber, *sla_open]


class DeliveryToday(BaseModel):
    model_config = ConfigDict(frozen=True)

    status: DeliveryDay
    late_minutes: int | None = None
    due_at: datetime | None = None
    received_at: datetime | None = None
    load_id: UUID | None = None
    unexpected_loads: int = 0  # loads received that day that matched no delivery due


class LastLoad(BaseModel):
    model_config = ConfigDict(frozen=True)

    load_id: UUID
    status: str
    received_at: datetime
    trust_score: float | None
    rows: int | None
    flagged_rows: int | None


class LastPipelineRun(BaseModel):
    model_config = ConfigDict(frozen=True)

    outcome: str
    at: datetime
    run_by: str


class MonitoringRow(BaseModel):
    model_config = ConfigDict(frozen=True)

    feed_id: UUID
    feed_code: str
    feed_name: str
    owner_id: str | None
    product_code: str | None
    schedule_kind: Literal["recurring", "one_time", "not_set"]
    schedule: str | None  # one line, as the feed page writes it
    delivery: DeliveryToday
    last_load: LastLoad | None
    held_loads: int
    open_exception_groups: int
    open_drift_findings: int
    breaking_drift: bool
    pipeline: LastPipelineRun | None
    next_expected: datetime | None
    consumers: int
    severity: Severity
    reasons: list[str]
    open_defects: OpenCounts = NO_DEFECTS  # phase 7.25: shown, never a reason for red or amber
    on_call: list[OnCallItem] = []  # phase 7.40, T3: what the person on call needs; empty when nothing is open


class Counts(BaseModel):
    model_config = ConfigDict(frozen=True)

    red: int
    amber: int
    green: int


class Alert(BaseModel):
    model_config = ConfigDict(frozen=True)

    at: datetime
    kind: Literal["delivery_missing", "load_held", "impact"]
    feed_id: UUID | None
    feed_code: str
    severity: str | None  # an impact notice's own severity
    text: str


class MonitoringShown(StepResult):
    outcome: Literal["monitoring_shown"] = "monitoring_shown"
    date: date
    is_today: bool
    as_of: datetime
    counts: Counts
    rows: list[MonitoringRow]
    alerts: list[Alert]
    history_note: str | None
    defects: OpenCounts = NO_DEFECTS  # phase 7.25: every open defect, the ones of no feed too


class NoRegisteredFeeds(StepResult):
    outcome: Literal["no_registered_feeds"] = "no_registered_feeds"


class DateInFuture(StepResult):
    outcome: Literal["date_in_future"] = "date_in_future"
    date: date
    today: date


MonitoringResult = Annotated[MonitoringShown | NoRegisteredFeeds | DateInFuture, Field(discriminator="outcome")]


def _delivery_of_day(shown, *, start: datetime, end: datetime) -> tuple[DeliveryToday, str, str | None, datetime | None]:
    """(that day's delivery, the schedule kind, its words, the next expected delivery) from step 7.21's read (assumption 16)."""
    if not isinstance(shown, (DeliveriesShown, OneTimeShown)):  # schedule_not_set
        return DeliveryToday(status="not_scheduled"), "not_set", None, None
    if isinstance(shown, OneTimeShown):
        return DeliveryToday(status="one_time"), "one_time", shown.schedule.describe(), None
    due = next((r for r in shown.rows if start <= r.due_at < end), None)
    unexpected = [u for u in shown.unexpected if start <= u.received_at < end]
    nxt = shown.figures.next_expected
    kind, words = "recurring", shown.schedule.describe()
    if due is not None:
        return DeliveryToday(status=due.timing, late_minutes=due.late_minutes, due_at=due.due_at, received_at=due.received_at,
                             load_id=due.load_id, unexpected_loads=len(unexpected)), kind, words, nxt
    if nxt is not None and start <= nxt < end:
        return DeliveryToday(status="awaited", due_at=nxt, unexpected_loads=len(unexpected)), kind, words, nxt
    status: DeliveryDay = "unexpected" if unexpected else "not_due"
    return DeliveryToday(status=status, unexpected_loads=len(unexpected)), kind, words, nxt


def monitoring_for(session: Session, *, day: date | None = None, now: datetime | None = None,
                   settings: Settings | None = None) -> MonitoringResult:
    """Read only. `day` is a UTC day, today by default (assumption 15); a day after today is date_in_future. `settings` gives the
    SLA the open defects are judged by (phase 7.25)."""
    now = now or datetime.now(UTC)
    settings = settings or Settings(_env_file=None)
    today = now.astimezone(UTC).date()
    day = day or today
    if day > today:
        return DateInFuture(date=day, today=today)
    feeds = FeedRepository(session).list("registered")
    if not feeds:
        return NoRegisteredFeeds()
    start = datetime.combine(day, time.min, tzinfo=UTC)
    end = start + timedelta(days=1)
    as_of = now if day == today else end
    groups = [g for g in managed_groups(session, now=as_of) if g.received_at <= as_of]
    lineage = Lineage(session, [f.id for f in feeds])
    all_defects, defects_of = open_counts_by_feed(session, settings=settings, now=now)
    rows = [_row(session, feed, start=start, end=end, as_of=as_of, groups=groups, lineage=lineage,
                 defects=defects_of.get(feed.id, NO_DEFECTS)) for feed in feeds]
    rows.sort(key=lambda r: (_SEVERITY_ORDER[r.severity], r.feed_code))
    counts = Counts(red=sum(r.severity == "red" for r in rows), amber=sum(r.severity == "amber" for r in rows),
                    green=sum(r.severity == "green" for r in rows))
    return MonitoringShown(date=day, is_today=day == today, as_of=as_of, counts=counts, rows=rows,
                           alerts=recent_alerts(session, as_of=as_of), history_note=None if day == today else HISTORY_NOTE,
                           defects=all_defects)


def _row(session: Session, feed, *, start: datetime, end: datetime, as_of: datetime, groups, lineage: Lineage,
         defects: OpenCounts = NO_DEFECTS) -> MonitoringRow:
    delivery, kind, words, next_expected = _delivery_of_day(
        deliveries_for_feed(session, feed.id, window="all", now=as_of), start=start, end=end)
    registration = FeedRegistrationRepository(session).current(feed.id)
    product = ProductRepository(session).for_feed(feed.id)
    last = session.execute(
        select(LoadRow, LoadCertificationRow).outerjoin(LoadCertificationRow, LoadCertificationRow.load_id == LoadRow.id)
        .where(LoadRow.feed_id == feed.id, LoadRow.purpose == "scheduled", LoadRow.received_at <= as_of)
        .order_by(LoadRow.received_at.desc(), LoadRow.id).limit(1)).first()
    latest_held = last is not None and last[0].status == "held"
    breaking = latest_held and last[0].arrival_outcome == "breaking_held"
    held_ids = session.scalars(select(LoadRow.id).where(
        LoadRow.feed_id == feed.id, LoadRow.purpose == "scheduled", LoadRow.status == "held", LoadRow.received_at <= as_of))
    open_loads = {i for i in held_ids if not lineage.released_by(i, as_of)}  # a rerun released by then closes the hold
    open_groups = sum(g.feed_id == feed.id and g.load_id in open_loads and g.group_state in OPEN_STATES for g in groups)
    drift = drift_of_feed(session, feed.id)
    drifted_by = next((r.received_at for r in [lineage.loads.get(drift.load_id)] if r is not None), None) if drift.load_id else None
    open_drift = sum(a.status == "pending" for a in drift.actions) if drifted_by is not None and drifted_by <= as_of else 0
    run = session.execute(select(PipelineRunRow.outcome, PipelineRunRow.created_at, PipelineRunRow.run_by).where(
        PipelineRunRow.feed_id == feed.id, PipelineRunRow.created_at <= as_of)
        .order_by(PipelineRunRow.created_at.desc(), PipelineRunRow.id).limit(1)).first()
    consumers, _roles = consumers_of_feed(session, feed.id, product, str)
    sla = sorted(open_breaches(session, [feed.id], as_of=as_of), key=lambda b: (b.breached_at, b.event))  # phase 7.31
    wait = DependencyRepository(session).waits_open_at([feed.id], as_of).get(feed.id)  # phase 7.32a
    severity, reasons = severity_of(delivery.status, late_minutes=delivery.late_minutes, latest_held=latest_held,
                                    breaking_drift=breaking, open_groups=open_groups,
                                    pipeline_failed=run is not None and run.outcome != "passed",
                                    running_long=any(b.event == "running_long" for b in sla),
                                    sla_open=[b.line for b in sla],
                                    rule_error=latest_held and bool(RuleErrorRepository(session).for_load(last[0].id)),
                                    waiting_for=wait_names(wait) if wait is not None else ())  # 7.41: and jobs
    load, cert = last if last is not None else (None, None)
    return MonitoringRow(
        feed_id=feed.id, feed_code=feed.code, feed_name=feed.name, owner_id=registration.owner_id if registration else feed.owner_id,
        product_code=product.code if product else None, schedule_kind=kind, schedule=words, delivery=delivery,
        last_load=None if load is None else LastLoad(
            load_id=load.id, status=load.status, received_at=load.received_at,
            trust_score=float(cert.trust_score) if cert else None, rows=cert.rows if cert else None,
            flagged_rows=cert.flagged_rows if cert else None),
        held_loads=len(open_loads), open_exception_groups=open_groups, open_drift_findings=open_drift, breaking_drift=breaking,
        pipeline=None if run is None else LastPipelineRun(outcome=run.outcome, at=run.created_at, run_by=run.run_by),
        next_expected=next_expected, consumers=len(consumers), severity=severity, reasons=reasons, open_defects=defects,
        on_call=on_call_items(session, feed.id, as_of=as_of, breaches=sla, held=list(open_loads), wait=wait))


def recent_alerts(session: Session, *, as_of: datetime) -> list[Alert]:
    """The last 20 up to `as_of` (assumption 22): missing deliveries told, held scheduled loads and impact notices."""
    found: list[Alert] = []
    for alert, feed_code in session.execute(select(DeliveryAlertRow, FeedRow.code).join(FeedRow, FeedRow.id == DeliveryAlertRow.feed_id)
                                            .where(DeliveryAlertRow.created_at <= as_of)
                                            .order_by(DeliveryAlertRow.created_at.desc()).limit(ALERTS_SHOWN)):
        found.append(Alert(at=alert.created_at, kind="delivery_missing", feed_id=alert.feed_id, feed_code=feed_code, severity=None,
                           text=f"Delivery missing: {feed_code}, due {alert.due_at.astimezone(UTC):%Y-%m-%d %H:%M} UTC"))
    for load, feed_code, cert in session.execute(
            select(LoadRow, FeedRow.code, LoadCertificationRow).join(FeedRow, FeedRow.id == LoadRow.feed_id)
            .outerjoin(LoadCertificationRow, LoadCertificationRow.load_id == LoadRow.id)
            .where(LoadRow.status == "held", LoadRow.purpose == "scheduled", LoadRow.received_at <= as_of)
            .order_by(LoadRow.received_at.desc()).limit(ALERTS_SHOWN)):
        broken = [e.rule_key for e in RuleErrorRepository(session).for_load(load.id)]  # 7.33b
        why = ("breaking structure change" if load.arrival_outcome == "breaking_held"
               else f"rule error: {', '.join(broken)}" if broken
               else f"trust score {cert.trust_score} is below the release threshold" if cert else "held")
        found.append(Alert(at=load.received_at, kind="load_held", feed_id=load.feed_id, feed_code=feed_code, severity=None,
                           text=f"Load held: {feed_code}, {why}"))
    for record in session.scalars(select(ImpactRecordRow).where(
            ImpactRecordRow.created_at <= as_of, ImpactRecordRow.kind.not_in(_DUPLICATES_OF_OTHER_ALERTS))
            .order_by(ImpactRecordRow.created_at.desc()).limit(ALERTS_SHOWN)):
        found.append(Alert(at=record.created_at, kind="impact", feed_id=record.feed_id, feed_code=record.feed_code,
                           severity=record.severity, text=record.summary))
    found.sort(key=lambda a: a.at, reverse=True)
    return found[:ALERTS_SHOWN]
