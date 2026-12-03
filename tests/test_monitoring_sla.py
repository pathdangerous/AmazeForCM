"""Phase 7.31, T4 (plan docs/plans/phase-7.31.md, assumption 20): Monitoring shows open SLA breaches. An open running_long breach
makes a row amber ("Running long"); every open breach adds the reason "SLA <event> open at level <n>", which colours nothing."""

from __future__ import annotations

from datetime import timedelta

from core.repositories.loads import LoadRepository
from core.steps.monitoring import MonitoringShown, monitoring_for, severity_of
from tests.configured import certified_load
from tests.test_sla_check import check, live_feed

ONE = [{"level": 1, "minutes": 0, "recipients": ["dev-exceptions"]}]


def row_of(session, code, now):
    shown = monitoring_for(session, now=now)
    assert isinstance(shown, MonitoringShown)
    return next(r for r in shown.rows if r.feed_code == code)


def test_severity_of_running_long_is_amber_and_an_open_breach_is_a_reason_only():
    assert severity_of("on_time", late_minutes=None, latest_held=False, breaking_drift=False, open_groups=0,
                       pipeline_failed=False, running_long=True) == ("amber", ["Running long"])
    severity, reasons = severity_of("on_time", late_minutes=None, latest_held=False, breaking_drift=False, open_groups=0,
                                    pipeline_failed=False, sla_open=[("failed", 2)])
    assert (severity, reasons) == ("green", ["SLA failed open at level 2"])


def test_a_load_left_received_with_an_open_running_long_breach_is_amber(db_session):
    feed, gl = live_feed(db_session, "syn_mon_long", running_long=ONE, running_long_minutes=30)
    load = LoadRepository(db_session).create(feed_id=feed, file_ref=f"local://raw/{feed}/x.csv", purpose="scheduled",
                                             go_live_id=gl.id)
    now = LoadRepository(db_session).get(load.id).received_at + timedelta(minutes=31)
    check(db_session, feed, now)
    row = row_of(db_session, "syn_mon_long", now)
    assert row.severity == "amber"
    assert "Running long" in row.reasons and "SLA running long open at level 1" in row.reasons


def test_an_open_failed_breach_is_a_reason_beside_the_red_held_load_and_goes_when_it_closes(db_session):
    feed, _ = live_feed(db_session, "syn_mon_failed", failed=ONE)
    held = certified_load(db_session, feed, "held")
    now = LoadRepository(db_session).get(held.id).finished_at + timedelta(seconds=1)
    check(db_session, feed, now)
    row = row_of(db_session, "syn_mon_failed", now)
    # the held load's flagged rows are an open exception group too; the SLA line comes after every colour reason
    assert row.severity == "red" and row.reasons[0] == "Latest load held" and row.reasons[-1] == "SLA failed open at level 1"
    certified_load(db_session, feed, "released")
    later = now + timedelta(minutes=1)
    check(db_session, feed, later)
    assert "SLA failed open at level 1" not in row_of(db_session, "syn_mon_failed", later).reasons
