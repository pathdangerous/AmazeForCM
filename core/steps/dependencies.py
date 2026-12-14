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

Phase 7.41 (plan docs/plans/phase-7.41.md, assumptions 8 to 12): a feed may depend on external jobs too. A job is ready when
it has reported `finished` for the feed's business date (a one-time feed: when its latest report is `finished`); gate(),
waiting() and the re-try treat it like a feed, and the wait's words name both kinds. A failed report is not ready.

A dependency is a person's setting, not an agent's proposal. The feed row is locked first, then the advisory lock every change
of dependencies takes (the guard takes it too), so the cycle check sees every other change. The step flushes; the caller commits.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Collection, Sequence
from contextlib import AbstractContextManager
from datetime import UTC, date, datetime, time, timedelta
from typing import Literal, NamedTuple
from uuid import UUID
from zoneinfo import ZoneInfo

from pydantic import BaseModel, ConfigDict
from sqlalchemy import select
from sqlalchemy.orm import Session

from core.domain.dependencies import DependencyFeed, DependencyJob, DependencyVersion, OpenWait
from core.domain.external_jobs import ExternalJobRun
from core.repositories.dependencies import DependencyRepository
from core.repositories.external_jobs import ExternalJobRepository
from core.repositories.feeds import FeedRepository
from core.repositories.run_events import RunEventRepository
from core.repositories.schedules import FeedScheduleRepository
from core.repositories.tables import LoadRow
from core.repositories.teams import TeamRepository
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


class UnknownExternalJob(DependencyRefused):
    """Phase 7.41: a job id that is no external job."""

    outcome = "job_not_found"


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


JobToday = Literal["finished", "failed", "not_reported"]


class JobLink(BaseModel):
    """Phase 7.41: an external job as the Dependencies panel shows it: its owner team and its report for this feed's business
    date now (A14; a one-time feed: its latest report). `today` is None when the caller gives no `now`."""

    model_config = ConfigDict(frozen=True)

    job_id: UUID
    code: str
    name: str
    owner_team_id: UUID
    owner_team: str
    today: JobToday | None = None
    at: datetime | None = None  # when the report of `today` was received


class DependenciesShown(StepResult):
    outcome: Literal["dependencies_shown"] = "dependencies_shown"
    feed_id: UUID
    chain: Chain | None = None  # phase 7.40: only when the caller gives `now`
    current: DependencyVersion | None
    versions: list[DependencyVersion]
    dependents: list[DependencyFeed]  # the feeds whose current version names this one
    open_wait: OpenWait | None
    choices: list[DependencyFeed]  # the registered feeds this one may depend on (not itself)
    jobs: list[JobLink] = []  # phase 7.41: the current version's external jobs
    job_choices: list[JobLink] = []  # phase 7.41: every external job, by code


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


def set_dependencies(session: Session, *, feed_id: UUID, depends_on: list[UUID], user: User,
                     depends_on_jobs: list[UUID] | None = None) -> DependenciesSaved:
    """FeedNotFound for an unknown feed. The caller's role (backend team) is checked by the API. Phase 7.41: depends_on_jobs is
    the whole list of external jobs; None keeps the current version's (A11). A job is never in a cycle (it depends on
    nothing)."""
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
    jobs = None if depends_on_jobs is None else list(dict.fromkeys(depends_on_jobs))
    if jobs:
        known = ExternalJobRepository(session).current_of(jobs)
        unknown = [str(j) for j in jobs if j not in known]
        if unknown:
            raise UnknownExternalJob(f"Not an external job: {', '.join(unknown)}")
    graph = repo.current_graph()
    graph[feed_id] = wanted
    for dep in wanted:
        path = _path(graph, dep, feed_id)
        if path is not None:
            codes = [f.code for f in repo.feeds([feed_id, *path])]
            raise DependencyCycle(f"That would make a cycle: {' depends on '.join(codes)}")
    return DependenciesSaved(version=repo.add_version(feed_id=feed_id, depends_on=wanted, depends_on_jobs=jobs,
                                                      decided_by=user.id))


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
    job_choices = _job_links(session, feed_id, now)
    named = [j.job_id for j in versions[-1].depends_on_jobs] if versions else []
    by_id = {j.job_id: j for j in job_choices}
    return DependenciesShown(feed_id=feed_id, current=versions[-1] if versions else None, versions=versions,
                             dependents=repo.feeds(dependents), open_wait=repo.open_wait(feed_id),
                             choices=sorted(choices, key=lambda f: f.code), chain=chain,
                             jobs=[by_id[j] for j in named if j in by_id], job_choices=job_choices)


def _job_links(session: Session, feed_id: UUID, now: datetime | None) -> list[JobLink]:
    """Phase 7.41, A14: every external job with its owner team and, given `now`, its report for this feed's business date."""
    jobs = ExternalJobRepository(session).list_current()
    if not jobs:
        return []
    teams = TeamRepository(session).current_of(j.owner_team_id for j in jobs)
    when = business_date(session, feed_id, now) if now is not None else None
    links = []
    for job in jobs:
        today, at = None, None
        if when is not None:
            run = _job_run(session, job.job_id, when[0], when[2])
            today, at = ("not_reported", None) if run is None else (run.outcome, run.reported_at)
        team = teams.get(job.owner_team_id)
        links.append(JobLink(job_id=job.job_id, code=job.code, name=job.name, owner_team_id=job.owner_team_id,
                             owner_team=team.name if team else "(unknown team)", today=today, at=at))
    return links


# ---------------------------------------------------------------- T2: waiting, not loading


class WaitingOnDependency(StepResult):
    outcome: Literal["waiting_on_dependency"] = "waiting_on_dependency"
    feed_id: UUID
    business_date: date
    waiting_on: list[DependencyFeed]
    since: datetime | None  # the open wait's moment; None for a rerun (it writes no wait)
    message: str
    waiting_on_jobs: list[DependencyJob] = []  # phase 7.41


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


def _job_run(session: Session, job_id: UUID, day: date, one_time: bool) -> ExternalJobRun | None:
    """Phase 7.41, A8: the report that decides. Scheduled: the finished report for `day`, else the latest for `day`; one-time:
    the job's latest report, whatever its date. None: no report."""
    repo = ExternalJobRepository(session)
    if one_time:
        latest = repo.latest_runs(job_id, 1)
        return latest[0] if latest else None
    runs = repo.runs_for_date(job_id, day)
    return next((r for r in runs if r.outcome == "finished"), runs[-1] if runs else None)


class Readiness(NamedTuple):
    day: date
    feeds: dict[UUID, UUID | None]  # per dependency feed: its ready load (None: not ready)
    jobs: dict[UUID, ExternalJobRun | None]  # phase 7.41, per external job: the report that decides (A8)

    @property
    def missing_feeds(self) -> list[UUID]:
        return [d for d, load in self.feeds.items() if load is None]

    @property
    def missing_jobs(self) -> list[UUID]:
        return [j for j, run in self.jobs.items() if run is None or run.outcome != "finished"]

    @property
    def ready(self) -> bool:
        return not self.missing_feeds and not self.missing_jobs


def _readiness(session: Session, feed_id: UUID, at: datetime) -> Readiness:
    """The business date and, per dependency of the current version, whether it is ready."""
    day, zone, one_time = business_date(session, feed_id, at)
    current = DependencyRepository(session).current(feed_id)
    deps = [d.feed_id for d in current.depends_on] if current else []
    jobs = [j.job_id for j in current.depends_on_jobs] if current else []
    return Readiness(day, {d: _ready(session, d, day, zone, one_time) for d in deps},
                     {j: _job_run(session, j, day, one_time) for j in jobs})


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


def _and(names: Sequence[str]) -> str:
    return names[0] if len(names) == 1 else f"{', '.join(names[:-1])} and {names[-1]}"


def _job_words(job: DependencyJob, run: ExternalJobRun | None = None) -> str:
    """Phase 7.41, A9: "external job CODE", with " (failed at HH:MM UTC)" when the report that decides failed."""
    if run is not None and run.outcome == "failed":
        return f"external job {job.code} (failed at {run.reported_at.astimezone(UTC):%H:%M} UTC)"
    return f"external job {job.code}"


def _message(feeds: list[DependencyFeed], day: date,
             jobs: Sequence[tuple[DependencyJob, ExternalJobRun | None]] = ()) -> str:
    """7.32a's words for feeds only; with a job (phase 7.41, A9) both kinds, "... and external job X to report for D"."""
    if not jobs:
        return f"Waiting for {', '.join(f.code for f in feeds)} to release data for {day.isoformat()}."
    return f"Waiting for {_and([*(f.code for f in feeds), *(_job_words(j, r) for j, r in jobs)])} to report for {day.isoformat()}."


def _ready_words(readiness: Readiness, day: date, by: str) -> str:
    if readiness.jobs:
        return f"Every feed and external job it waited on was ready for {day.isoformat()} ({by})."
    return f"Every feed it waited on released data for {day.isoformat()} ({by})."


def waiting(session: Session, feed_id: UUID, *, at: datetime) -> WaitingOnDependency | None:
    """Read only: the dependencies not ready for the business date of `at` (the rerun path, assumption 11)."""
    readiness = _readiness(session, feed_id, at)
    if readiness.ready:
        return None
    repo = DependencyRepository(session)
    feeds, jobs = repo.feeds(readiness.missing_feeds), repo.jobs(readiness.missing_jobs)
    return WaitingOnDependency(feed_id=feed_id, business_date=readiness.day, waiting_on=feeds, waiting_on_jobs=jobs,
                               since=None,
                               message=_message(feeds, readiness.day, [(j, readiness.jobs[j.job_id]) for j in jobs]))


def gate(session: Session, *, feed_id: UUID, now: datetime, by: str) -> WaitingOnDependency | None:
    """Before a fetch-and-load (assumptions 9 and 10). A feed with no dependency and no open wait: None, nothing locked or
    written. Else the feed row is locked; an open wait of an earlier business date is closed business_date_over; if every
    dependency is ready an open wait is closed dependencies_ready and the answer is None; otherwise the one open wait is kept
    (or written) and the answer is waiting_on_dependency. Flushes; the caller commits. Phase 7.41: external jobs count as
    dependencies; the lock order is unchanged (the feed row only: readiness reads the job reports without a lock)."""
    repo = DependencyRepository(session)
    current = repo.current(feed_id)
    if (current is None or not (current.depends_on or current.depends_on_jobs)) and repo.open_wait(feed_id) is None:
        return None
    FeedRepository(session).lock(feed_id)
    readiness = _readiness(session, feed_id, now)
    day = readiness.day
    wait = repo.open_wait(feed_id)
    if wait is not None and wait.business_date < day:
        repo.close_wait(wait, reason="business_date_over", detail=f"The business date {wait.business_date} is over ({by}).",
                        at=now)
        wait = None
    if readiness.ready:
        if wait is not None:
            repo.close_wait(wait, reason="dependencies_ready", detail=_ready_words(readiness, day, by), at=now)
        _tell(session, feed_id, day, readiness.feeds, how="wait_closed" if wait is not None else "load_started", at=now)
        return None
    if wait is None:
        wait = repo.add_wait(feed_id=feed_id, business_date=day, waiting_on=readiness.missing_feeds,
                             waiting_on_jobs=readiness.missing_jobs, at=now)
    return _answer(wait, readiness.jobs)


def _answer(wait: OpenWait, reports: dict[UUID, ExternalJobRun | None] | None = None) -> WaitingOnDependency:
    reports = reports or {}
    return WaitingOnDependency(feed_id=wait.feed_id, business_date=wait.business_date, waiting_on=wait.waiting_on,
                               waiting_on_jobs=wait.waiting_on_jobs, since=wait.at,
                               message=_message(wait.waiting_on, wait.business_date,
                                                [(j, reports.get(j.job_id)) for j in wait.waiting_on_jobs]))


def wait_words(wait: OpenWait) -> str:
    """What a late breach adds while the feed waits (assumption 14). Phase 7.41: the jobs too ("external job X")."""
    if not wait.waiting_on_jobs:
        return (f"It is waiting for {', '.join(f.code for f in wait.waiting_on)} to release data for "
                f"{wait.business_date.isoformat()}.")
    return f"It is waiting for {_and(wait_names(wait))} to report for {wait.business_date.isoformat()}."


def wait_names(wait: OpenWait) -> list[str]:
    """Phase 7.41: what an open wait waits on, feeds by code then "external job CODE" (Monitoring's reason)."""
    return [*(f.code for f in wait.waiting_on), *(_job_words(j) for j in wait.waiting_on_jobs)]


# ---------------------------------------------------------------- T3: it continues on its own


class WaitsRetried(BaseModel):
    model_config = ConfigDict(frozen=True)

    resumed: int = 0  # closed dependencies_ready, and the fetch-and-load called
    expired: int = 0  # closed business_date_over, nothing loaded
    still_waiting: int = 0


def _settle(session: Session, feed_id: UUID, now: datetime, by: str) -> str:
    """One open wait, in the caller's transaction: lock the feed, find the wait still open, then expired, waiting or ready."""
    FeedRepository(session).lock(feed_id)
    repo = DependencyRepository(session)
    wait = repo.open_wait(feed_id)
    if wait is None:
        return "gone"  # another check closed it while this one waited on the feed row
    readiness = _readiness(session, feed_id, now)
    day = readiness.day
    if wait.business_date < day:
        repo.close_wait(wait, reason="business_date_over",
                        detail=f"The business date {wait.business_date} is over ({by}).", at=now)
        return "expired"
    if not readiness.ready:
        return "waiting"
    repo.close_wait(wait, reason="dependencies_ready", detail=_ready_words(readiness, wait.business_date, by), at=now)
    _tell(session, feed_id, day, readiness.feeds, how="wait_closed", at=now)
    return "ready"


def retry_waits(session_factory: Callable[[], AbstractContextManager[Session]], *, now: datetime,
                load: Callable[[UUID], object] | None, only: Collection[UUID] | None = None,
                by: str = "SLA check") -> WaitsRetried:
    """Every open wait (only waits a person or the daily job started: nothing else is loaded), each in its own transaction.
    A ready wait is closed and committed first, then `load` (the job's fetch-and-load) runs with no transaction held; a second
    check at once finds it closed. One feed's failure is logged and the others go on. Phase 7.41: `only` limits it to those
    feeds (the feeds that depend on a job that has just reported finished; None is every open wait, as before) and `by` names
    the caller in the closure's words."""
    with session_factory() as session:
        feeds = [w.feed_id for w in DependencyRepository(session).open_waits() if only is None or w.feed_id in only]
        session.rollback()
    counts = {"ready": 0, "expired": 0, "waiting": 0}
    for feed_id in feeds:
        with session_factory() as session:
            try:
                settled = _settle(session, feed_id, now, by)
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
