"""A feed's run benchmarks (phase 7.40, T2; plan docs/plans/phase-7.40.md, assumptions 10 to 12). Read only, computed by code,
no table; no model call.

runs_of(session, feed_id, now)   runs_shown: the last 30 scheduled loads (by received time), oldest first, each with its
                                 expected time (the 7.21 delivery it fills; none for an unexpected or one-time load), arrival
                                 delay, load duration and end to end; and the figures of benchmarks(). FeedNotFound.
benchmarks(runs)                 per measure: average, 90th percentile (nearest rank), slowest and latest, in minutes to one
                                 decimal; fewer than 2 values says so instead. The chart: load duration, oldest first.
"""

from __future__ import annotations

import math
from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from core.repositories.feeds import FeedRepository
from core.repositories.tables import LoadCertificationRow, LoadRow, LoadStageRow
from core.steps.deliveries import DeliveriesShown, deliveries_for_feed
from core.steps.result import StepResult

LAST = 30
FEWER_THAN_TWO = "Fewer than 2 loads: no figure yet."
Measure = Literal["arrival_delay", "load_duration", "end_to_end"]
LABELS: dict[str, str] = {"arrival_delay": "Arrival delay (received − expected)",
                          "load_duration": "Load duration (started → certified)",
                          "end_to_end": "End to end (expected → certified)"}


class RunTimes(BaseModel):
    """What one load's figures are computed from."""

    model_config = ConfigDict(frozen=True)

    load_id: UUID
    received_at: datetime
    status: str
    expected_at: datetime | None = None
    started_at: datetime | None = None  # the first stage's start
    certified_at: datetime | None = None


class Run(RunTimes):
    arrival_delay_minutes: float | None = None
    load_minutes: float | None = None
    end_to_end_minutes: float | None = None


class Point(BaseModel):
    model_config = ConfigDict(frozen=True)

    load_id: UUID
    received_at: datetime
    minutes: float


class Figures(BaseModel):
    model_config = ConfigDict(frozen=True)

    measure: Measure
    label: str
    count: int
    average: float | None = None
    p90: float | None = None
    slowest: Point | None = None
    latest: Point | None = None
    note: str | None = None  # FEWER_THAN_TWO instead of figures


class Benchmarks(BaseModel):
    model_config = ConfigDict(frozen=True)

    runs: list[Run]
    measures: list[Figures]
    chart: list[Point]  # load duration, oldest first; empty with fewer than 2 points


class RunsShown(StepResult, Benchmarks):
    outcome: Literal["runs_shown"] = "runs_shown"
    feed_id: UUID
    last: int = LAST


def _minutes(start: datetime | None, end: datetime | None) -> float | None:
    return None if start is None or end is None else round((end - start).total_seconds() / 60, 1)


def _figures(measure: Measure, points: list[Point]) -> Figures:
    if len(points) < 2:
        return Figures(measure=measure, label=LABELS[measure], count=len(points), note=FEWER_THAN_TWO)
    values = sorted(p.minutes for p in points)
    slowest = max(points, key=lambda p: p.minutes)  # the first of equals: the oldest
    return Figures(measure=measure, label=LABELS[measure], count=len(points),
                   average=round(sum(values) / len(values), 1), p90=values[math.ceil(0.9 * len(values)) - 1],
                   slowest=slowest, latest=points[-1])


def benchmarks(times: list[RunTimes]) -> Benchmarks:
    """`times` oldest first. The latest of a measure is the newest load that has the measure (A11)."""
    runs = [Run(**t.model_dump(), arrival_delay_minutes=_minutes(t.expected_at, t.received_at),
                load_minutes=_minutes(t.started_at, t.certified_at),
                end_to_end_minutes=_minutes(t.expected_at, t.certified_at)) for t in times]
    series: dict[Measure, list[Point]] = {
        m: [Point(load_id=r.load_id, received_at=r.received_at, minutes=v) for r in runs
            if (v := getattr(r, field)) is not None]
        for m, field in (("arrival_delay", "arrival_delay_minutes"), ("load_duration", "load_minutes"),
                         ("end_to_end", "end_to_end_minutes"))}
    durations = series["load_duration"]
    return Benchmarks(runs=runs, measures=[_figures(m, points) for m, points in series.items()],
                      chart=durations if len(durations) >= 2 else [])


def runs_of(session: Session, feed_id: UUID, *, now: datetime) -> RunsShown:
    FeedRepository(session).get(feed_id)  # FeedNotFound
    loads = list(session.execute(
        select(LoadRow.id, LoadRow.received_at, LoadRow.status).where(LoadRow.feed_id == feed_id, LoadRow.purpose == "scheduled")
        .order_by(LoadRow.received_at.desc(), LoadRow.id.desc()).limit(LAST)))[::-1]
    ids = [x.id for x in loads]
    started = dict(session.execute(select(LoadStageRow.load_id, func.min(LoadStageRow.started_at))
                                   .where(LoadStageRow.load_id.in_(ids)).group_by(LoadStageRow.load_id)).all()) if ids else {}
    certified = dict(session.execute(select(LoadCertificationRow.load_id, LoadCertificationRow.created_at)
                                     .where(LoadCertificationRow.load_id.in_(ids))).all()) if ids else {}
    deliveries = deliveries_for_feed(session, feed_id, window="all", now=now) if ids else None
    expected = ({r.load_id: r.due_at for r in deliveries.rows if r.load_id is not None}
                if isinstance(deliveries, DeliveriesShown) else {})
    shown = benchmarks([RunTimes(load_id=x.id, received_at=x.received_at, status=x.status, expected_at=expected.get(x.id),
                                 started_at=started.get(x.id), certified_at=certified.get(x.id)) for x in loads])
    return RunsShown(feed_id=feed_id, **shown.model_dump())
