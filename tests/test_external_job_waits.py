"""Phase 7.41, T2 (plan docs/plans/phase-7.41.md, assumptions 8 to 12): a feed may depend on an external job, a job Amaze does
not run. Until the job has reported `finished` for the feed's business date (a one-time feed: until its latest report is
`finished`), the feed waits exactly as it waits for a dependency feed: 7.32a's gate, one open wait, the same answer. A failed
report is not ready, and the words say when it failed. No model call.

World: 7.32a's B (live, daily 06:30 UTC) depending on the job UPSTREAM_EOD, owned by a team. NOW is 07:00 UTC, so B's business
date is NOW.date()."""

from __future__ import annotations

from datetime import UTC, date, timedelta

import pytest
from sqlalchemy import func, select

from core.domain.external_jobs import ExternalJobEdit
from core.domain.schedule import ScheduleInput
from core.domain.teams import TeamInput
from core.repositories.dependencies import DependencyRepository
from core.repositories.external_jobs import ExternalJobRepository
from core.repositories.schedules import FeedScheduleRepository
from core.repositories.tables import DependencyWaitRow, ProposalLogEntry
from core.repositories.teams import TeamRepository
from core.steps.dependencies import WaitingOnDependency, set_dependencies, wait_words, waiting
from tests.configured import certified_load
from tests.test_dependency_waits import NOW, TEAM, feed_a, job, scheduled_loads, sources, world  # noqa: F401 (fixtures)

pytestmark = pytest.mark.anyio

DAY = NOW.date()


def external_job(session, code: str = "UPSTREAM_EOD"):
    team = TeamRepository(session).add_version(team=TeamInput(name="Upstream ops", side="receiver", users=["dev-operator"]),
                                               decided_by=TEAM.id)
    return ExternalJobRepository(session).add_version(
        job=ExternalJobEdit(name="Upstream end of day", owner_team_id=team.team_id), code=code, decided_by=TEAM.id)


def report(session, job_id, outcome: str, *, day: date = DAY, minutes_ago: int = 20):
    return ExternalJobRepository(session).add_run(job_id=job_id, business_date=day, outcome=outcome,
                                                  reported_at=NOW - timedelta(minutes=minutes_ago), detail=None)


@pytest.fixture
def on_job(db_session, world):
    """B depends on the job only (a new version of 7.32a's world: A is no longer named)."""
    _a, b = world
    upstream = external_job(db_session)
    set_dependencies(db_session, feed_id=b, depends_on=[], depends_on_jobs=[upstream.job_id], user=TEAM)
    db_session.commit()
    return upstream.job_id, b


def waits(session, feed) -> list[DependencyWaitRow]:
    return list(session.scalars(select(DependencyWaitRow).where(DependencyWaitRow.feed_id == feed)))


def test_a_feed_waits_for_a_job_that_has_not_reported(db_session, job, on_job):
    upstream, b = on_job
    logs = db_session.scalar(select(func.count()).select_from(ProposalLogEntry))
    answer = job.fetch_and_load(b)
    assert isinstance(answer, WaitingOnDependency)
    assert answer.waiting_on == [] and [j.code for j in answer.waiting_on_jobs] == ["UPSTREAM_EOD"]
    assert answer.message == f"Waiting for external job UPSTREAM_EOD to report for {DAY.isoformat()}."
    (row,) = waits(db_session, b)
    assert (row.waiting_on, row.waiting_on_jobs, row.business_date) == ([], [upstream], DAY)
    assert job.fetch_and_load(b).outcome == "waiting_on_dependency" and len(waits(db_session, b)) == 1  # one wait
    assert scheduled_loads(db_session, b) == []
    assert db_session.scalar(select(func.count()).select_from(ProposalLogEntry)) == logs  # no model call


def test_a_finished_report_for_another_date_does_not_release_it(db_session, job, on_job):
    upstream, b = on_job
    report(db_session, upstream, "finished", day=DAY - timedelta(days=1))
    db_session.commit()
    assert job.fetch_and_load(b).outcome == "waiting_on_dependency"
    assert scheduled_loads(db_session, b) == []


def test_failed_then_finished_releases_it(db_session, job, on_job):
    upstream, b = on_job
    failed = report(db_session, upstream, "failed", minutes_ago=25)
    db_session.commit()
    answer = job.fetch_and_load(b)
    assert answer.outcome == "waiting_on_dependency"
    at = failed.reported_at.astimezone(UTC).strftime("%H:%M")
    assert answer.message == (f"Waiting for external job UPSTREAM_EOD (failed at {at} UTC) to report for {DAY.isoformat()}.")
    report(db_session, upstream, "finished", minutes_ago=5)
    db_session.commit()
    assert job.fetch_and_load(b) == {"fetch": "fetched", "load": "released"}
    assert [x.status for x in scheduled_loads(db_session, b)] == ["released"]
    closed = DependencyRepository(db_session).open_wait(b)
    assert closed is None


def test_a_one_time_feed_needs_the_jobs_latest_report_finished(db_session, job, on_job):
    upstream, b = on_job
    FeedScheduleRepository(db_session).add_version(feed_id=b, schedule=ScheduleInput(kind="one_time"),
                                                   decided_by="dev-backend-team")
    report(db_session, upstream, "finished", day=DAY - timedelta(days=3), minutes_ago=3 * 24 * 60)
    report(db_session, upstream, "failed", day=DAY - timedelta(days=1), minutes_ago=24 * 60)
    db_session.commit()
    answer = waiting(db_session, b, at=NOW)  # the latest report failed: not ready
    assert answer is not None and "external job UPSTREAM_EOD (failed at " in answer.message
    report(db_session, upstream, "finished", day=DAY - timedelta(days=1), minutes_ago=10)  # any date: the latest is finished
    db_session.commit()
    assert waiting(db_session, b, at=NOW) is None
    assert job.fetch_and_load(b) == {"fetch": "fetched", "load": "released"}


def test_a_mixed_feed_and_job_dependency(db_session, job, world):
    a, b = world
    upstream = external_job(db_session).job_id
    set_dependencies(db_session, feed_id=b, depends_on=[a], depends_on_jobs=[upstream], user=TEAM)
    db_session.commit()
    answer = job.fetch_and_load(b)
    assert [f.code for f in answer.waiting_on] == ["syn_dw_a"] and [j.code for j in answer.waiting_on_jobs] == ["UPSTREAM_EOD"]
    assert answer.message == f"Waiting for syn_dw_a and external job UPSTREAM_EOD to report for {DAY.isoformat()}."
    wait = DependencyRepository(db_session).open_wait(b)
    assert wait_words(wait) == f"It is waiting for syn_dw_a and external job UPSTREAM_EOD to report for {DAY.isoformat()}."
    certified_load(db_session, a, "released", received_at=NOW - timedelta(minutes=30))  # the feed is ready, the job is not
    db_session.commit()
    assert waiting(db_session, b, at=NOW).message == f"Waiting for external job UPSTREAM_EOD to report for {DAY.isoformat()}."
    assert job.fetch_and_load(b).outcome == "waiting_on_dependency"
    report(db_session, upstream, "finished")
    db_session.commit()
    assert job.fetch_and_load(b) == {"fetch": "fetched", "load": "released"}


def test_a_feed_only_wait_keeps_its_7_32a_words(db_session, job, world):
    _a, b = world
    answer = job.fetch_and_load(b)
    assert answer.message == f"Waiting for syn_dw_a to release data for {DAY.isoformat()}."
    assert answer.waiting_on_jobs == []


def test_saving_feeds_only_keeps_the_jobs_and_an_unknown_job_is_refused(db_session, on_job, world):
    upstream, b = on_job
    a, _ = world
    saved = set_dependencies(db_session, feed_id=b, depends_on=[a], user=TEAM)  # an old body: the jobs are kept
    assert [j.job_id for j in saved.version.depends_on_jobs] == [upstream]
    from core.steps.dependencies import DependencyRefused

    with pytest.raises(DependencyRefused) as refused:
        set_dependencies(db_session, feed_id=b, depends_on=[a], depends_on_jobs=[a], user=TEAM)
    assert refused.value.outcome == "job_not_found"
