"""Phase 7.32a, T3 (plan docs/plans/phase-7.32a.md, assumptions 9 to 14): the SLA check re-tries each open dependency wait. Once
every feed B waits on has released data for the business date it closes the wait and runs B's fetch-and-load, once even when
two checks run at once; a wait whose business date is over is closed without loading; a late breach opened while B waits names
the feeds it waits on. `now` is injected."""

from __future__ import annotations

import threading
from contextlib import nullcontext
from datetime import timedelta

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from apps.api.jobs import SlaCheck
from core.repositories.dependencies import DependencyRepository
from core.repositories.tables import DependencyWaitClosureRow, SlaBreachRow
from core.steps.dependencies import retry_waits, set_dependencies
from tests.conftest import fresh_schema, replay_ddl
from tests.configured import certified_load
from tests.test_dependency_waits import NOW, TEAM, feed_a, job, scheduled_loads, sources, world  # noqa: F401 (fixtures)
from tests.test_sla_check import GRACE, LADDER, NOW as GONE_LIVE, check, live_feed, next_due

pytestmark = pytest.mark.anyio


def closures(session, feed) -> list[str]:
    return list(session.scalars(select(DependencyWaitClosureRow.reason).where(DependencyWaitClosureRow.feed_id == feed)))


def test_the_next_check_after_a_release_loads_b_and_closes_the_wait(db_session, job, world):
    a, b = world
    assert job.fetch_and_load(b).outcome == "waiting_on_dependency"
    check_ = SlaCheck(session_factory=lambda: nullcontext(db_session), dropzone_root=None, load_now=job.fetch_and_load)
    assert check_.run(now=NOW + timedelta(minutes=5)).waits_resumed == 0  # still not released: nothing loads
    assert scheduled_loads(db_session, b) == []
    certified_load(db_session, a, "released", received_at=NOW - timedelta(minutes=30))
    db_session.commit()
    done = check_.run(now=NOW + timedelta(minutes=10))
    assert (done.waits_resumed, done.waits_expired) == (1, 0)
    assert [x.status for x in scheduled_loads(db_session, b)] == ["released"]
    assert closures(db_session, b) == ["dependencies_ready"]
    assert DependencyRepository(db_session).open_wait(b) is None


def test_a_wait_whose_business_date_is_over_is_closed_without_loading(db_session, world):
    a, b = world
    DependencyRepository(db_session).add_wait(feed_id=b, business_date=NOW.date() - timedelta(days=1), waiting_on=[a],
                                              at=NOW - timedelta(days=1))
    db_session.commit()
    loads = []
    done = retry_waits(lambda: nullcontext(db_session), now=NOW, load=loads.append)
    assert (done.resumed, done.expired, loads) == (0, 1, [])
    assert closures(db_session, b) == ["business_date_over"]


def test_a_late_breach_opened_while_b_waits_names_the_feeds_it_waits_on(db_session):
    b, _ = live_feed(db_session, "syn_dr_late", live_at=GONE_LIVE, late=LADDER)
    a = feed_a(db_session, "syn_dr_upstream")
    set_dependencies(db_session, feed_id=b, depends_on=[a], user=TEAM)
    due = next_due()
    DependencyRepository(db_session).add_wait(feed_id=b, business_date=due.date(), waiting_on=[a], at=due)
    assert check(db_session, b, due + GRACE + timedelta(minutes=1)).opened == 1
    (detail,) = db_session.scalars(select(SlaBreachRow.detail).where(SlaBreachRow.feed_id == b))
    assert f"It is waiting for syn_dr_upstream to release data for {due.date().isoformat()}." in detail


@pytest.fixture
def committed(test_database_url, offline_ddl):
    with fresh_schema(test_database_url, "dep_race") as (engine, _url, _schema):
        replay_ddl(engine, offline_ddl)
        with Session(engine) as session:
            b, _ = live_feed(session, "syn_dr_race_b")
            a = feed_a(session, "syn_dr_race_a")
            set_dependencies(session, feed_id=b, depends_on=[a], user=TEAM)
            certified_load(session, a, "released", received_at=NOW - timedelta(minutes=30))
            DependencyRepository(session).add_wait(feed_id=b, business_date=NOW.date(), waiting_on=[a], at=NOW)
            session.commit()
        yield engine, b


def test_two_checks_at_once_load_b_once(committed):
    engine, b = committed
    barrier, errors, loads = threading.Barrier(2), [], []

    def one():
        try:
            barrier.wait(5)
            retry_waits(lambda: Session(engine), now=NOW + timedelta(minutes=1), load=loads.append)
        except Exception as exc:  # pragma: no cover - reported below
            errors.append(exc)

    threads = [threading.Thread(target=one) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(30)
    assert errors == [] and loads == [b]
    with Session(engine) as session:
        assert closures(session, b) == ["dependencies_ready"]
