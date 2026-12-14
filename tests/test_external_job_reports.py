"""Phase 7.41, T3 (plan docs/plans/phase-7.41.md, assumptions 5 to 7): POST /api/external/jobs/{code}/runs, the header
X-Amaze-Service-Key. Every typed outcome, in the plan's order, and a wait that closes after a finished report. The key is the
secret EXTERNAL_JOB_SERVICE_KEY (the Secrets port; here the process environment). The clock is core/clock, set to NOW."""

from __future__ import annotations

from datetime import timedelta

import pytest
from sqlalchemy import func, select

from core.repositories.dependencies import DependencyRepository
from core.repositories.tables import DependencyWaitClosureRow, ExternalJobRunRow
from core.steps.dependencies import set_dependencies
from ports.config import Settings
from tests.conftest import running_app
from tests.test_dependency_waits import NOW, TEAM, job, scheduled_loads, sources, world  # noqa: F401 (fixtures)
from tests.test_external_job_waits import external_job

pytestmark = pytest.mark.anyio

KEY = "test-service-key-7-41"
DAY = NOW.date()
URL = "/api/external/jobs/UPSTREAM_EOD/runs"
SIGNED = {"X-Amaze-Service-Key": KEY}


class Immediate:
    """A scheduler whose run_soon runs the work at once, on the test's thread."""

    def __init__(self):
        self.kicked: list[str] = []

    def run_soon(self, job_id, func, *, delay_seconds: float = 0.0):
        self.kicked.append(job_id)
        func()


@pytest.fixture
def keyed(monkeypatch):
    monkeypatch.setenv("EXTERNAL_JOB_SERVICE_KEY", KEY)
    monkeypatch.setattr("core.clock.now", lambda: NOW)


@pytest.fixture
async def client(db_session, migrated_engine, keyed):
    async with running_app(engine=migrated_engine, settings=Settings(_env_file=None), session=db_session) as c:
        yield c


@pytest.fixture
def upstream(db_session):
    made = external_job(db_session)
    db_session.commit()
    return made


def runs(session) -> int:
    return session.scalar(select(func.count()).select_from(ExternalJobRunRow))


def body(outcome: str = "finished", day=DAY, **more) -> dict:
    return {"business_date": day.isoformat(), "outcome": outcome, **more}


async def test_no_key_set_is_503_and_nothing_is_read(client, upstream, db_session, monkeypatch):
    monkeypatch.delenv("EXTERNAL_JOB_SERVICE_KEY")
    answer = await client.post(URL, json=body(), headers=SIGNED)
    assert answer.status_code == 503 and answer.json()["detail"]["outcome"] == "service_key_not_set"
    assert runs(db_session) == 0


async def test_a_missing_or_wrong_key_is_401_and_never_echoed(client, upstream, db_session):
    for headers in ({}, {"X-Amaze-Service-Key": "wrong"}, {"X-Amaze-Service-Key": KEY + "x"}):
        answer = await client.post(URL, json=body(), headers=headers)
        assert answer.status_code == 401 and answer.json()["detail"]["outcome"] == "bad_service_key"
        assert KEY not in answer.text
    bad_body = await client.post(URL, json={"outcome": "done"}, headers={})  # the key is checked before the body
    assert bad_body.status_code == 401
    assert runs(db_session) == 0


async def test_an_unknown_code_is_404_job_not_found(client, upstream):
    answer = await client.post("/api/external/jobs/NO_SUCH_JOB/runs", json=body(), headers=SIGNED)
    assert answer.status_code == 404 and answer.json()["detail"]["outcome"] == "job_not_found"
    lower = await client.post("/api/external/jobs/upstream_eod/runs", json=body(), headers=SIGNED)  # exact match
    assert lower.status_code == 404


async def test_a_date_more_than_a_day_ahead_is_422_date_in_future(client, upstream, db_session):
    answer = await client.post(URL, json=body(day=DAY + timedelta(days=2)), headers=SIGNED)
    assert answer.status_code == 422 and answer.json()["detail"]["outcome"] == "date_in_future"
    assert runs(db_session) == 0
    tomorrow = await client.post(URL, json=body(day=DAY + timedelta(days=1)), headers=SIGNED)
    assert tomorrow.status_code == 201, tomorrow.text


async def test_a_bad_body_is_422_as_today(client, upstream):
    assert (await client.post(URL, json={"business_date": DAY.isoformat(), "outcome": "done"}, headers=SIGNED)).status_code == 422


async def test_run_recorded_then_already_recorded(client, upstream, db_session):
    first = await client.post(URL, json=body(detail="batch 42"), headers=SIGNED)
    assert first.status_code == 201, first.text
    recorded = first.json()
    assert recorded["outcome"] == "run_recorded" and recorded["job_code"] == "UPSTREAM_EOD"
    assert recorded["run"]["outcome"] == "finished" and recorded["run"]["detail"] == "batch 42"
    assert recorded["run"]["reported_at"].startswith(NOW.date().isoformat())  # the server's clock
    assert "retry_feeds" not in recorded
    again = await client.post(URL, json=body(), headers=SIGNED)
    assert again.status_code == 200 and again.json()["outcome"] == "already_recorded"
    assert again.json()["run"]["id"] == recorded["run"]["id"]
    assert runs(db_session) == 1


async def test_failed_twice_is_one_row_then_finished_then_failed_is_409(client, upstream, db_session):
    assert (await client.post(URL, json=body("failed"), headers=SIGNED)).status_code == 201
    repeat = await client.post(URL, json=body("failed"), headers=SIGNED)
    assert repeat.status_code == 200 and repeat.json()["outcome"] == "already_recorded"
    assert (await client.post(URL, json=body("finished"), headers=SIGNED)).status_code == 201
    late = await client.post(URL, json=body("failed"), headers=SIGNED)
    assert late.status_code == 409 and late.json()["detail"]["outcome"] == "report_after_finished"
    assert runs(db_session) == 2
    other_day = await client.post(URL, json=body("failed", day=DAY - timedelta(days=1)), headers=SIGNED)
    assert other_day.status_code == 201  # another date is another run


async def test_a_finished_report_closes_the_wait_and_the_feed_loads(client, upstream, db_session, job, world):
    from apps.api.main import app

    _a, b = world
    set_dependencies(db_session, feed_id=b, depends_on=[], depends_on_jobs=[upstream.job_id], user=TEAM)
    db_session.commit()
    assert job.fetch_and_load(b).outcome == "waiting_on_dependency"
    scheduler = Immediate()
    app.state.scheduler, app.state.daily_fetch = scheduler, job
    try:
        failed = await client.post(URL, json=body("failed"), headers=SIGNED)
        assert failed.status_code == 201 and scheduler.kicked == []  # a failed report re-tries nothing (A7)
        answer = await client.post(URL, json=body(), headers=SIGNED)
        assert answer.status_code == 201, answer.text
    finally:
        del app.state.daily_fetch
    assert scheduler.kicked == ["external-job-waits"]
    assert DependencyRepository(db_session).open_wait(b) is None
    closure = db_session.scalars(select(DependencyWaitClosureRow).where(DependencyWaitClosureRow.feed_id == b)).one()
    assert closure.reason == "dependencies_ready" and "external job UPSTREAM_EOD reported finished" in closure.detail
    assert [x.status for x in scheduled_loads(db_session, b)] == ["released"]


async def test_the_dependencies_api_saves_and_shows_jobs(client, upstream, db_session, world):
    a, b = world
    team = {"X-Dev-User": "dev-backend-team"}
    url = f"/api/amaze/feeds/{b}/load-dependencies"
    saved = await client.post(url, json={"depends_on": [str(a)], "depends_on_jobs": [str(upstream.job_id)]}, headers=team)
    assert saved.status_code == 200, saved.text
    assert [j["code"] for j in saved.json()["version"]["depends_on_jobs"]] == ["UPSTREAM_EOD"]
    shown = (await client.get(url, headers={"X-Dev-User": "dev-data-steward"})).json()
    assert [(j["code"], j["owner_team"]) for j in shown["job_choices"]] == [("UPSTREAM_EOD", "Upstream ops")]
    kept = await client.post(url, json={"depends_on": [str(a)]}, headers=team)  # an older body keeps the jobs
    assert [j["code"] for j in kept.json()["version"]["depends_on_jobs"]] == ["UPSTREAM_EOD"]
    unknown = await client.post(url, json={"depends_on": [], "depends_on_jobs": [str(a)]}, headers=team)
    assert unknown.status_code == 422 and "Not an external job" in unknown.json()["detail"]
    removed = await client.post(url, json={"depends_on": [str(a)], "depends_on_jobs": []}, headers=team)
    assert removed.json()["version"]["depends_on_jobs"] == []
