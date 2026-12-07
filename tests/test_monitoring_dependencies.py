"""Phase 7.32a, T4 (plan docs/plans/phase-7.32a.md, assumption 15): Monitoring gives a feed with an open dependency wait the amber
reason "Waiting for <codes>"; a closed wait colours nothing."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from core.repositories.dependencies import DependencyRepository
from core.steps.dependencies import set_dependencies
from core.steps.monitoring import severity_of
from tests.test_dependency_waits import TEAM, feed_a
from tests.test_monitoring_sla import row_of
from tests.test_sla_check import live_feed


def test_severity_of_a_wait_is_amber():
    assert severity_of("on_time", late_minutes=None, latest_held=False, breaking_drift=False, open_groups=0,
                       pipeline_failed=False, waiting_for=["syn_a"]) == ("amber", ["Waiting for syn_a"])


def test_an_open_wait_is_amber_waiting_for_and_a_closed_one_is_not(db_session):
    now = datetime(2026, 11, 2, 7, 0, tzinfo=UTC)  # no wall clock (7.36e)
    b, _ = live_feed(db_session, "syn_mon_wait_b", live_at=now)
    a = feed_a(db_session, "syn_mon_wait_a")
    set_dependencies(db_session, feed_id=b, depends_on=[a], user=TEAM)
    repo = DependencyRepository(db_session)
    wait = repo.add_wait(feed_id=b, business_date=now.date(), waiting_on=[a], at=now - timedelta(minutes=5))
    row = row_of(db_session, "syn_mon_wait_b", now)
    assert row.severity == "amber" and "Waiting for syn_mon_wait_a" in row.reasons
    repo.close_wait(wait, reason="dependencies_ready", detail="Synthetic.", at=now - timedelta(minutes=1))
    assert "Waiting for syn_mon_wait_a" not in row_of(db_session, "syn_mon_wait_b", now).reasons
