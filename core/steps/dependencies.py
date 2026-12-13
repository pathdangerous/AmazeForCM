"""A feed waits for the feeds it depends on (phase 7.32a; plan docs/plans/phase-7.32a.md). No model call, no clock of its own.

T1  set_dependencies(...)   dependencies_saved (a new version); refused: dependency_cycle, not_registered, self_dependency (422).
    dependencies_of(...)    dependencies_shown: the version in force, every version, the feeds that depend on this one, the
                            open wait, and the registered feeds a person may choose.
    set_successors(...)     phase 7.40, T4: successors_saved, Runs before: a new version of each feed added or removed (none for
                            a feed unchanged), in one transaction, the checks run on the whole new graph first (A17).
    dependencies_of(..., now)  phase 7.40: also the chain, each predecessor and successor's state on this feed's business
                            date now (A18).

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
from core.repositories.run_events import RunEventRepository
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


ChainState = Literal["released", "held", "failed", "running", "waiting", "not_yet_arrived"]
CHAIN_STATE = {"released": "released", "held": "held", "failed_rolled_back": "failed", "abandoned": "failed",
               "quarantined": "failed", "received": "running", "loaded": "running"}


class ChainLink(BaseModel):
    model_config = ConfigDict(frozen=True)

    feed_id: UUID
    code: str
    name: str
    state: ChainState
    load_id: UUID | None = None
    received_at: datetime | None = None


class Chain(BaseModel):
    model_config = ConfigDict(frozen=True)

    business_date: date
    predecessors: list[ChainLink]  # Runs after, by code
    successors: list[ChainLink]  # Runs before, by code


class SuccessorsSaved(StepResult):
    outcome: Literal["successors_saved"] = "successors_saved"
    feed_id: UUID
    versions: list[DependencyVersion]  # one per feed added or removed, by feed id; none for a feed unchanged


class DependenciesShown(StepResult):
    outcome: Literal["dependencies_shown"] = "dependencies_shown"
    feed_id: UUID
    chain: Chain | None = None  # phase 7.40: only when the caller gives `now`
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


def set_successors(session: Session, *, feed_id: UUID, runs_before: list[UUID], user: User) -> SuccessorsSaved:
    """Phase 7.40, A17. The list is exact. Every feed row touched (this one, the named, the current successors) is locked in id
    order, then the advisory lock; every check runs before anything is written, so one refusal writes nothing."""
    feeds = FeedRepository(session)
    repo = DependencyRepository(session)
    wanted = list(dict.fromkeys(runs_before))
    feeds.get(feed_id)  # FeedNotFound
    current = set(repo.dependents(feed_id))
    existing = {f.feed_id for f in repo.feeds([*wanted, *current]) if f.code != "(deleted feed)"}
    for each in sorted({feed_id, *existing}, key=str):
        feeds.lock(each)
    repo.lock()
    current = set(repo.dependents(feed_id))  # again, under the locks
    if feed_id in wanted:
        raise SelfDependency(f"{feeds.get(feed_id).code} cannot run before itself")
    bad = [f.code if f.code != "(deleted feed)" else str(f.feed_id) for f in repo.feeds([feed_id, *wanted])
           if f.code == "(deleted feed)" or feeds.get(f.feed_id).stage not in REGISTERED]
    if bad:
        raise NotRegistered(f"Not a registered feed: {', '.join(bad)}")
    graph = repo.current_graph()
    changed = [f for f in sorted({*wanted, *current}, key=str) if (f in wanted) != (f in current)]
    for f in changed:
        deps = [d for d in graph.get(f, []) if d != feed_id]
        graph[f] = [*deps, feed_id] if f in wanted else deps
    for f in changed:
        if f in wanted:
            path = _path(graph, feed_id, f)  # f -> feed_id -> ... -> f
            if path is not None:
                codes = [x.code for x in repo.feeds([f, *path])]
                raise DependencyCycle(f"That would make a cycle: {' depends on '.join(codes)}")
    return SuccessorsSaved(feed_id=feed_id, versions=[repo.add_version(feed_id=f, depends_on=graph[f], decided_by=user.id)
                                                      for f in changed])


def _link(session: Session, feed: DependencyFeed, start: datetime, end: datetime, waiting: set[UUID]) -> ChainLink:
    load = session.execute(select(LoadRow.id, LoadRow.status, LoadRow.received_at).where(
        LoadRow.feed_id == feed.feed_id, LoadRow.purpose == "scheduled", LoadRow.received_at >= start,
        LoadRow.received_at < end).order_by(LoadRow.received_at.desc(), LoadRow.id.desc()).limit(1)).first()
    if load is None:
        return ChainLink(**feed.model_dump(), state="waiting" if feed.feed_id in waiting else "not_yet_arrived")
    return ChainLink(**feed.model_dump(), state=CHAIN_STATE.get(load.status, "running"), load_id=load.id,
                     received_at=load.received_at)


def _chain(session: Session, feed_id: UUID, now: datetime, before: list[UUID], after: list[UUID]) -> Chain:
    """A18: each feed's latest scheduled load received on this feed's business date, in this feed's zone."""
    day, zone, _one_time = business_date(session, feed_id, now)
    start = datetime.combine(day, time.min, tzinfo=zone)
    end = datetime.combine(day + timedelta(days=1), time.min, tzinfo=zone)
    repo = DependencyRepository(session)
    waiting = {w.feed_id for w in repo.open_waits()}

    def links(ids: list[UUID]) -> list[ChainLink]:
        return sorted((_link(session, f, start, end, waiting) for f in repo.feeds(ids) if f.code != "(deleted feed)"),
                      key=lambda x: x.code)
    return Chain(business_date=day, predecessors=links(before), successors=links(after))


def dependencies_of(session: Session, feed_id: UUID, *, now: datetime | None = None) -> DependenciesShown:
    """Read only. FeedNotFound for an unknown feed. With `now`, the chain too (phase 7.40)."""
    feeds = FeedRepository(session)
    feeds.get(feed_id)
    repo = DependencyRepository(session)
    versions = repo.list_for_feed(feed_id)
    choices = [DependencyFeed(feed_id=f.id, code=f.code, name=f.name)
               for stage in REGISTERED for f in feeds.list(stage) if f.id != feed_id]
    dependents = repo.dependents(feed_id)
    chain = None
    if now is not None:
        chain = _chain(session, feed_id, now, [d.feed_id for d in versions[-1].depends_on] if versions else [], dependents)
    return DependenciesShown(feed_id=feed_id, current=versions[-1] if versions else None, versions=versions,
                             dependents=repo.feeds(dependents), open_wait=repo.open_wait(feed_id),
                             choices=sorted(choices, key=lambda f: f.code), chain=chain)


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


def _ready(session: Session, dep: UUID, day: date, zone: ZoneInfo, one_time: bool) -> UUID | None:
    """Assumption 6: a released scheduled load received on `day` in B's zone; one-time B: A's latest scheduled load released.
    Phase 7.40: the ready load's id (its timeline names the feeds told), else None."""
    loads = select(LoadRow.id, LoadRow.status).where(LoadRow.feed_id == dep, LoadRow.purpose == "scheduled")
    if one_time:
        latest = session.execute(loads.order_by(LoadRow.received_at.desc()).limit(1)).first()
        return latest.id if latest is not None and latest.status == "released" else None
    start = datetime.combine(day, time.min, tzinfo=zone)
    end = datetime.combine(day + timedelta(days=1), time.min, tzinfo=zone)
    return session.scalars(select(LoadRow.id).where(LoadRow.feed_id == dep, LoadRow.purpose == "scheduled",
                                                    LoadRow.status == "released", LoadRow.received_at >= start,
                                                    LoadRow.received_at < end)
                           .order_by(LoadRow.received_at, LoadRow.id).limit(1)).first()


def _readiness(session: Session, feed_id: UUID, at: datetime) -> tuple[date, dict[UUID, UUID | None]]:
    """The business date and, per dependency of the current version, its ready load (None: not ready)."""
    day, zone, one_time = business_date(session, feed_id, at)
    current = DependencyRepository(session).current(feed_id)
    deps = [d.feed_id for d in current.depends_on] if current else []
    return day, {d: _ready(session, d, day, zone, one_time) for d in deps}


def _missing(session: Session, feed_id: UUID, at: datetime) -> tuple[date, list[UUID]]:
    day, ready = _readiness(session, feed_id, at)
    return day, [d for d, load in ready.items() if load is None]


def _tell(session: Session, feed_id: UUID, day: date, ready: dict[UUID, UUID | None], *, how: str, at: datetime) -> None:
    """Phase 7.40, assumption 7: one dependent_told run event on each dependency's ready load, once per load and dependent.
    The caller holds the dependent's feed lock, so the check and the write cannot race."""
    loads = [load for load in ready.values() if load is not None]
    if not loads:
        return
    feed = FeedRepository(session).get(feed_id)
    events = RunEventRepository(session)
    owners = {r.id: r.feed_id for r in session.execute(select(LoadRow.id, LoadRow.feed_id).where(LoadRow.id.in_(loads)))}
    for load in loads:
        if not events.told(load, feed_id):
            events.add(feed_id=owners[load], load_id=load, event="dependent_told", at=at,
                       detail={"feed_id": str(feed_id), "code": feed.code, "business_date": day.isoformat(), "how": how})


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
    day, ready = _readiness(session, feed_id, now)
    missing = [d for d, load in ready.items() if load is None]
    wait = repo.open_wait(feed_id)
    if wait is not None and wait.business_date < day:
        repo.close_wait(wait, reason="business_date_over", detail=f"The business date {wait.business_date} is over ({by}).",
                        at=now)
        wait = None
    if not missing:
        if wait is not None:
            repo.close_wait(wait, reason="dependencies_ready",
                            detail=f"Every feed it waited on released data for {day.isoformat()} ({by}).", at=now)
        _tell(session, feed_id, day, ready, how="wait_closed" if wait is not None else "load_started", at=now)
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
    day, ready = _readiness(session, feed_id, now)
    if wait.business_date < day:
        repo.close_wait(wait, reason="business_date_over",
                        detail=f"The business date {wait.business_date} is over (SLA check).", at=now)
        return "expired"
    if any(load is None for load in ready.values()):
        return "waiting"
    repo.close_wait(wait, reason="dependencies_ready",
                    detail=f"Every feed it waited on released data for {wait.business_date.isoformat()} (SLA check).", at=now)
    _tell(session, feed_id, day, ready, how="wait_closed", at=now)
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
