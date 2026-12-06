"""A feed waits for the feeds it depends on (phase 7.32a; plan docs/plans/phase-7.32a.md). No model call, no clock of its own.

T1  set_dependencies(...)   dependencies_saved (a new version); refused: dependency_cycle, not_registered, self_dependency (422).
    dependencies_of(...)    dependencies_shown: the version in force, every version, the feeds that depend on this one, the
                            open wait, and the registered feeds a person may choose.

T2  business_date(...)       the date of B's due instant (7.21's matching) in B's schedule time zone (assumption 5).
    waiting(...)             read only: waiting_on_dependency, or None when every dependency released data for that date.
    gate(...)                before a fetch-and-load: locks the feed, closes a wait whose date is over or whose dependencies
                             are ready, writes one open wait when one is not ready (assumptions 9 and 10).
T3  retry_waits(...)         the SLA check's re-try of every open wait (assumptions 12 and 13): closes it and calls `load`.

A dependency is a person's setting, not an agent's proposal. The feed row is locked first, then the advisory lock every change
of dependencies takes (the guard takes it too), so the cycle check sees every other change. The step flushes; the caller commits.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from contextlib import AbstractContextManager
from datetime import UTC, date, datetime, time, timedelta
from typing import Literal
from uuid import UUID
from zoneinfo import ZoneInfo

from pydantic import BaseModel, ConfigDict
from sqlalchemy import select
from sqlalchemy.orm import Session

from core.domain.dependencies import DependencyFeed, DependencyVersion, OpenWait
from core.repositories.dependencies import DependencyRepository
from core.repositories.feeds import FeedRepository
from core.repositories.schedules import FeedScheduleRepository
from core.repositories.tables import LoadRow
from core.steps.deliveries import _spans, due_instants
from core.steps.errors import StepInputError
from core.steps.result import StepResult
from ports.identity.base import User

REGISTERED = ("registered", "paused")
log = logging.getLogger(__name__)


class DependencyRefused(StepInputError):
    """A list the step refuses before anything is written. `outcome` names the refusal."""

    outcome = "dependency_refused"


class DependencyCycle(DependencyRefused):
    outcome = "dependency_cycle"


class NotRegistered(DependencyRefused):
    outcome = "not_registered"


class SelfDependency(DependencyRefused):
    outcome = "self_dependency"


class DependenciesSaved(StepResult):
    outcome: Literal["dependencies_saved"] = "dependencies_saved"
    version: DependencyVersion


class DependenciesShown(StepResult):
    outcome: Literal["dependencies_shown"] = "dependencies_shown"
    feed_id: UUID
    current: DependencyVersion | None
    versions: list[DependencyVersion]
    dependents: list[DependencyFeed]  # the feeds whose current version names this one
    open_wait: OpenWait | None
    choices: list[DependencyFeed]  # the registered feeds this one may depend on (not itself)


def _path(graph: dict[UUID, list[UUID]], start: UUID, goal: UUID) -> list[UUID] | None:
    """A path start -> ... -> goal through the graph, or None."""
    seen, stack = {start}, [[start]]
    while stack:
        path = stack.pop()
        if path[-1] == goal:
            return path
        for nxt in graph.get(path[-1], []):
            if nxt not in seen:
                seen.add(nxt)
                stack.append([*path, nxt])
    return None


def set_dependencies(session: Session, *, feed_id: UUID, depends_on: list[UUID], user: User) -> DependenciesSaved:
    """FeedNotFound for an unknown feed. The caller's role (backend team) is checked by the API."""
    feeds = FeedRepository(session)
    feed = feeds.lock(feed_id)
    repo = DependencyRepository(session)
    repo.lock()
    wanted = list(dict.fromkeys(depends_on))  # a feed named twice is named once
    if feed_id in wanted:
        raise SelfDependency(f"{feed.code} cannot depend on itself")
    named = repo.feeds(wanted)
    bad = [f.code if f.code != "(deleted feed)" else str(f.feed_id) for f in named
           if f.code == "(deleted feed)" or feeds.get(f.feed_id).stage not in REGISTERED]
    if bad:
        raise NotRegistered(f"Not a registered feed: {', '.join(bad)}")
    graph = repo.current_graph()
    graph[feed_id] = wanted
    for dep in wanted:
        path = _path(graph, dep, feed_id)
        if path is not None:
            codes = [f.code for f in repo.feeds([feed_id, *path])]
            raise DependencyCycle(f"That would make a cycle: {' depends on '.join(codes)}")
    return DependenciesSaved(version=repo.add_version(feed_id=feed_id, depends_on=wanted, decided_by=user.id))


def dependencies_of(session: Session, feed_id: UUID) -> DependenciesShown:
    """Read only. FeedNotFound for an unknown feed."""
    feeds = FeedRepository(session)
    feeds.get(feed_id)
    repo = DependencyRepository(session)
    versions = repo.list_for_feed(feed_id)
    choices = [DependencyFeed(feed_id=f.id, code=f.code, name=f.name)
               for stage in REGISTERED for f in feeds.list(stage) if f.id != feed_id]
    return DependenciesShown(feed_id=feed_id, current=versions[-1] if versions else None, versions=versions,
                             dependents=repo.feeds(repo.dependents(feed_id)), open_wait=repo.open_wait(feed_id),
                             choices=sorted(choices, key=lambda f: f.code))


# ---------------------------------------------------------------- T2: waiting, not loading


class WaitingOnDependency(StepResult):
    outcome: Literal["waiting_on_dependency"] = "waiting_on_dependency"
    feed_id: UUID
    business_date: date
    waiting_on: list[DependencyFeed]
    since: datetime | None  # the open wait's moment; None for a rerun (it writes no wait)
    message: str


def business_date(session: Session, feed_id: UUID, at: datetime) -> tuple[date, ZoneInfo, bool]:
    """(the business date, its time zone, whether the feed is one-time or has no schedule). Assumption 5: the due instant whose
    7.21 span holds `at`; else the latest due at or before `at`; else `at`. One-time or no schedule: `at`'s date."""
    versions = FeedScheduleRepository(session).list_for_feed(feed_id)
    if not versions or versions[-1].kind == "one_time":
        zone = ZoneInfo(versions[-1].timezone) if versions else ZoneInfo("UTC")
        return at.astimezone(zone).date(), zone, True
    dues = due_instants(versions, at - timedelta(days=40), at + timedelta(days=2))
    slot = next((d for d, (low, high) in zip(dues, _spans(dues)) if low <= at < high), None)
    if slot is None:
        slot = next((d for d in reversed(dues) if d.at <= at), None)
    by_version = {v.version: v for v in versions}
    zone = ZoneInfo(by_version[slot.schedule_version].timezone if slot else versions[-1].timezone)
    return (slot.at if slot else at).astimezone(zone).date(), zone, False


def _ready(session: Session, dep: UUID, day: date, zone: ZoneInfo, one_time: bool) -> bool:
    """Assumption 6: a released scheduled load received on `day` in B's zone; one-time B: A's latest scheduled load released."""
    loads = select(LoadRow.status).where(LoadRow.feed_id == dep, LoadRow.purpose == "scheduled")
    if one_time:
        return session.scalars(loads.order_by(LoadRow.received_at.desc()).limit(1)).first() == "released"
    start = datetime.combine(day, time.min, tzinfo=zone)
    end = datetime.combine(day + timedelta(days=1), time.min, tzinfo=zone)
    return session.scalars(loads.where(LoadRow.status == "released", LoadRow.received_at >= start,
                                       LoadRow.received_at < end).limit(1)).first() is not None


def _missing(session: Session, feed_id: UUID, at: datetime) -> tuple[date, list[UUID]]:
    day, zone, one_time = business_date(session, feed_id, at)
    current = DependencyRepository(session).current(feed_id)
    deps = [d.feed_id for d in current.depends_on] if current else []
    return day, [d for d in deps if not _ready(session, d, day, zone, one_time)]


def _message(feeds: list[DependencyFeed], day: date) -> str:
    return f"Waiting for {', '.join(f.code for f in feeds)} to release data for {day.isoformat()}."


def waiting(session: Session, feed_id: UUID, *, at: datetime) -> WaitingOnDependency | None:
    """Read only: the dependencies not ready for the business date of `at` (the rerun path, assumption 11)."""
    day, missing = _missing(session, feed_id, at)
    if not missing:
        return None
    feeds = DependencyRepository(session).feeds(missing)
    return WaitingOnDependency(feed_id=feed_id, business_date=day, waiting_on=feeds, since=None, message=_message(feeds, day))


def gate(session: Session, *, feed_id: UUID, now: datetime, by: str) -> WaitingOnDependency | None:
    """Before a fetch-and-load (assumptions 9 and 10). A feed with no dependency and no open wait: None, nothing locked or
    written. Else the feed row is locked; an open wait of an earlier business date is closed business_date_over; if every
    dependency is ready an open wait is closed dependencies_ready and the answer is None; otherwise the one open wait is kept
    (or written) and the answer is waiting_on_dependency. Flushes; the caller commits."""
    repo = DependencyRepository(session)
    current = repo.current(feed_id)
    if (current is None or not current.depends_on) and repo.open_wait(feed_id) is None:
        return None
    FeedRepository(session).lock(feed_id)
    day, missing = _missing(session, feed_id, now)
    wait = repo.open_wait(feed_id)
    if wait is not None and wait.business_date < day:
        repo.close_wait(wait, reason="business_date_over", detail=f"The business date {wait.business_date} is over ({by}).",
                        at=now)
        wait = None
    if not missing:
        if wait is not None:
            repo.close_wait(wait, reason="dependencies_ready",
                            detail=f"Every feed it waited on released data for {day.isoformat()} ({by}).", at=now)
        return None
    if wait is None:
        wait = repo.add_wait(feed_id=feed_id, business_date=day, waiting_on=missing, at=now)
    return _answer(wait)


def _answer(wait: OpenWait) -> WaitingOnDependency:
    return WaitingOnDependency(feed_id=wait.feed_id, business_date=wait.business_date, waiting_on=wait.waiting_on,
                               since=wait.at, message=_message(wait.waiting_on, wait.business_date))


def wait_words(wait: OpenWait) -> str:
    """What a late breach adds while the feed waits (assumption 14)."""
    return f"It is waiting for {', '.join(f.code for f in wait.waiting_on)} to release data for {wait.business_date.isoformat()}."


# ---------------------------------------------------------------- T3: it continues on its own


class WaitsRetried(BaseModel):
    model_config = ConfigDict(frozen=True)

    resumed: int = 0  # closed dependencies_ready, and the fetch-and-load called
    expired: int = 0  # closed business_date_over, nothing loaded
    still_waiting: int = 0


def _settle(session: Session, feed_id: UUID, now: datetime) -> str:
    """One open wait, in the caller's transaction: lock the feed, find the wait still open, then expired, waiting or ready."""
    FeedRepository(session).lock(feed_id)
    repo = DependencyRepository(session)
    wait = repo.open_wait(feed_id)
    if wait is None:
        return "gone"  # another check closed it while this one waited on the feed row
    day, missing = _missing(session, feed_id, now)
    if wait.business_date < day:
        repo.close_wait(wait, reason="business_date_over",
                        detail=f"The business date {wait.business_date} is over (SLA check).", at=now)
        return "expired"
    if missing:
        return "waiting"
    repo.close_wait(wait, reason="dependencies_ready",
                    detail=f"Every feed it waited on released data for {wait.business_date.isoformat()} (SLA check).", at=now)
    return "ready"


def retry_waits(session_factory: Callable[[], AbstractContextManager[Session]], *, now: datetime,
                load: Callable[[UUID], object] | None) -> WaitsRetried:
    """Every open wait (only waits a person or the daily job started: nothing else is loaded), each in its own transaction.
    A ready wait is closed and committed first, then `load` (the job's fetch-and-load) runs with no transaction held; a second
    check at once finds it closed. One feed's failure is logged and the others go on."""
    with session_factory() as session:
        feeds = [w.feed_id for w in DependencyRepository(session).open_waits()]
        session.rollback()
    counts = {"ready": 0, "expired": 0, "waiting": 0}
    for feed_id in feeds:
        with session_factory() as session:
            try:
                settled = _settle(session, feed_id, now)
                session.commit()
            except Exception:
                session.rollback()
                log.exception("re-trying the dependency wait of feed %s failed", feed_id)
                continue
        if settled in counts:
            counts[settled] += 1
        if settled == "ready" and load is not None:
            try:
                load(feed_id)
            except Exception:  # NotLive, LoadInProgress or a failure: logged; the wait is closed either way
                log.exception("the fetch-and-load of feed %s after its dependencies were ready failed", feed_id)
    return WaitsRetried(resumed=counts["ready"], expired=counts["expired"], still_waiting=counts["waiting"])
