"""Phase 7.32a, T2 (plan docs/plans/phase-7.32a.md, assumptions 5 to 11): before a fetch-and-load of feed B (the daily job, Load
now, the rerun) each feed A that B depends on must have a released scheduled load received on B's business date. If one has
not, B is neither fetched nor loaded, one dependency_waits row is written and the answer is waiting_on_dependency.

The clock is injected: NOW is the latest 07:00 UTC in the past, so B's default schedule (daily 06:30 UTC, 120 minutes wait
period) gives the business date NOW.date(), and every received_at here is in the database clock's past."""

from __future__ import annotations

from contextlib import nullcontext
from datetime import UTC, datetime, time, timedelta

import pytest
from sqlalchemy import func, select

from apps.api.jobs import DailyFetch
from core.domain.profiling import FileColumn
from core.domain.schedule import ScheduleInput
from core.repositories.feeds import FeedRepository
from core.repositories.loads import LoadRepository
from core.repositories.schedules import FeedScheduleRepository
from core.repositories.source_fetches import SourceFetchRepository
from core.repositories.tables import DependencyWaitRow
from core.steps.dependencies import WaitingOnDependency, set_dependencies
from ports.connectors.local_file import LocalFileConnector
from ports.identity.dev import DevIdentity
from ports.storage.local import LocalBlobStore
from tests.configured import approved_mapping, certified_load, go_live
from tests.onboarded import registered_feed

pytestmark = pytest.mark.anyio

TEAM = DevIdentity().get_user("dev-backend-team")
CSV = b"instr_id,trade_date,traded_qty\nsyn-0001,2026-11-02,120500\n"


def latest_seven() -> datetime:
    now = datetime.now(UTC)
    at = datetime.combine(now.date(), time(7, 0), tzinfo=UTC)
    return at if at < now else at - timedelta(days=1)


NOW = latest_seven()


@pytest.fixture
def sources(tmp_path):
    (tmp_path / "sources" / "files").mkdir(parents=True)
    (tmp_path / "sources" / "files" / "exchange_volumes.csv").write_bytes(CSV)
    return tmp_path / "sources"


@pytest.fixture
def job(db_session, sources, tmp_path):
    return DailyFetch(session_factory=lambda: nullcontext(db_session), blob_store=LocalBlobStore(tmp_path / "blob"),
                      connector_factory=lambda name: LocalFileConnector(sources), backend_team=lambda: ["dev-backend-team"],
                      clock=lambda: NOW)


def feed_a(session, code: str = "syn_dw_a"):
    feed = FeedRepository(session).create_candidate(code=code, name=code)
    registered_feed(session, feed.id)
    return feed.id


@pytest.fixture
def world(db_session, glossary):
    """B (live, reading the sample file) depends on A (registered, loads made by the test)."""
    b = FeedRepository(db_session).create_candidate(code="syn_dw_b", name="B", source_code="syn_exchange_volumes",
                                                    connector="local_file", source_ref="files/exchange_volumes.csv")
    registered_feed(db_session, b.id, columns=[FileColumn(name=n, type="VARCHAR", null_count=0, null_rate=0.0,
                                                          distinct_count=1) for n in ("instr_id", "trade_date", "traded_qty")])
    for field, key in (("instr_id", "instrument_id"), ("trade_date", "price_date"), ("traded_qty", "volume")):
        approved_mapping(db_session, b.id, field, key)
    go_live(db_session, b.id)
    a = feed_a(db_session)
    set_dependencies(db_session, feed_id=b.id, depends_on=[a], user=TEAM)
    db_session.commit()
    return a, b.id


def scheduled_loads(session, feed) -> list:
    return [x for x in LoadRepository(session).list_for_feed(feed) if x.purpose == "scheduled"]


def waits(session, feed) -> int:
    return session.scalar(select(func.count()).select_from(DependencyWaitRow).where(DependencyWaitRow.feed_id == feed))


def test_a_released_today_b_loads(db_session, job, world):
    a, b = world
    certified_load(db_session, a, "released", received_at=NOW - timedelta(minutes=30))
    db_session.commit()
    assert job.fetch_and_load(b) == {"fetch": "fetched", "load": "released"}
    assert waits(db_session, b) == 0


@pytest.mark.parametrize("a_state", ["held", "not_loaded", "released_yesterday"])
def test_b_waits_while_a_has_no_release_for_the_business_date(db_session, job, world, a_state):
    a, b = world
    if a_state == "held":
        certified_load(db_session, a, "held", received_at=NOW - timedelta(minutes=30))
    elif a_state == "released_yesterday":
        certified_load(db_session, a, "released", received_at=NOW - timedelta(days=1))
    db_session.commit()
    fetches = len(SourceFetchRepository(db_session).list_for_feed(b))
    assert job.run()["syn_dw_b"] == "waiting_on_dependency"
    assert scheduled_loads(db_session, b) == [] and len(SourceFetchRepository(db_session).list_for_feed(b)) == fetches
    assert waits(db_session, b) == 1
    answer = job.fetch_and_load(b)  # Load now while it waits: the same answer, no second row
    assert isinstance(answer, WaitingOnDependency) and answer.outcome == "waiting_on_dependency"
    assert [f.code for f in answer.waiting_on] == ["syn_dw_a"] and answer.business_date == NOW.date()
    assert answer.message == f"Waiting for syn_dw_a to release data for {NOW.date().isoformat()}."
    assert waits(db_session, b) == 1 and scheduled_loads(db_session, b) == []


def test_a_one_time_b_loads_when_as_latest_load_is_released(db_session, job, world):
    a, b = world
    FeedScheduleRepository(db_session).add_version(feed_id=b, schedule=ScheduleInput(kind="one_time"), decided_by="dev-backend-team")
    certified_load(db_session, a, "released", received_at=NOW - timedelta(days=3))  # any day: the latest is released
    db_session.commit()
    assert job.fetch_and_load(b) == {"fetch": "fetched", "load": "released"}


def test_the_rerun_of_a_held_b_waits_too_and_writes_no_wait(db_session, job, world):
    a, b = world
    held = certified_load(db_session, b, "held", received_at=NOW - timedelta(minutes=10))
    db_session.commit()
    answer = job.rerun_held_load(held.id, reason="Synthetic: fixed upstream.", user=DevIdentity().get_user("dev-exceptions"))
    assert isinstance(answer, WaitingOnDependency) and [f.code for f in answer.waiting_on] == ["syn_dw_a"]
    assert waits(db_session, b) == 0 and len(scheduled_loads(db_session, b)) == 1  # no new load, no wait row


async def test_load_now_answers_waiting_on_dependency_in_words(db_session, job, world, migrated_engine):
    from apps.api.main import app
    from ports.config import Settings
    from tests.conftest import running_app

    _a, b = world
    app.state.daily_fetch = job
    try:
        async with running_app(engine=migrated_engine, settings=Settings(_env_file=None), session=db_session) as client:
            response = await client.post(f"/api/amaze/feeds/{b}/loads", json={}, headers={"X-Dev-User": "dev-operations"})
    finally:
        del app.state.daily_fetch
    assert response.status_code == 200, response.text
    result = response.json()["result"]
    assert result["outcome"] == "waiting_on_dependency" and [f["code"] for f in result["waiting_on"]] == ["syn_dw_a"]
    assert result["message"].startswith("Waiting for syn_dw_a to release data for ")
