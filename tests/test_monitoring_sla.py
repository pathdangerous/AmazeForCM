"""Phase 7.31, T4 (plan docs/plans/phase-7.31.md, assumption 20): Monitoring shows open SLA breaches. An open running_long breach
makes a row amber ("Running long"); every open breach adds the reason "SLA <event> open at level <n>", which colours nothing.

Phase 7.39, T6 (plan docs/plans/phase-7.39.md, assumptions 13 and 14): the reason is "SLA " + the notice line of the highest
level sent (event, level, impact, teams and their on-call numbers); a breach with no team send keeps 7.31's words."""

from __future__ import annotations

from datetime import timedelta

from core.repositories.loads import LoadRepository
from core.steps.monitoring import MonitoringShown, monitoring_for, severity_of
from tests.configured import certified_load
from tests.test_sla_check import check, live_feed

ONE = [{"level": 1, "minutes": 0, "recipients": ["dev-exceptions"]}]
EOT = "SLA Exceptions over tolerance, level 1. Impact: not stated. Team: dev-exceptions, on call: not set."


def row_of(session, code, now):
    shown = monitoring_for(session, now=now)
    assert isinstance(shown, MonitoringShown)
    return next(r for r in shown.rows if r.feed_code == code)


def test_severity_of_running_long_is_amber_and_an_open_breach_is_a_reason_only():
    assert severity_of("on_time", late_minutes=None, latest_held=False, breaking_drift=False, open_groups=0,
                       pipeline_failed=False, running_long=True) == ("amber", ["Running long"])
    line = "SLA Load failed, level 2. Impact: The desk cannot price. Team: Operations Head, on call: not set."
    severity, reasons = severity_of("on_time", late_minutes=None, latest_held=False, breaking_drift=False, open_groups=0,
                                    pipeline_failed=False, sla_open=[line])  # phase 7.39: the lines, made by the caller
    assert (severity, reasons) == ("green", [line])


def test_a_load_left_received_with_an_open_running_long_breach_is_amber(db_session):
    feed, gl = live_feed(db_session, "syn_mon_long", running_long=ONE, running_long_minutes=30)
    load = LoadRepository(db_session).create(feed_id=feed, file_ref=f"local://raw/{feed}/x.csv", purpose="scheduled",
                                             go_live_id=gl.id)
    now = LoadRepository(db_session).get(load.id).received_at + timedelta(minutes=31)
    check(db_session, feed, now)
    row = row_of(db_session, "syn_mon_long", now)
    assert row.severity == "amber"
    # phase 7.39: the converted ladder's level 1 is a one-member team named by the user id (no display name was passed)
    assert "Running long" in row.reasons
    assert "SLA Running long, level 1. Impact: not stated. Team: dev-exceptions, on call: not set." in row.reasons


def test_an_open_failed_breach_is_a_reason_beside_the_red_held_load_and_goes_when_it_closes(db_session):
    feed, _ = live_feed(db_session, "syn_mon_failed", failed=ONE)
    held = certified_load(db_session, feed, "held")
    now = LoadRepository(db_session).get(held.id).finished_at + timedelta(seconds=1)
    check(db_session, feed, now)
    row = row_of(db_session, "syn_mon_failed", now)
    # the held load's flagged rows are an open exception group too; the SLA line comes after every colour reason
    assert row.severity == "red" and row.reasons[0] == "Latest load held" and row.reasons[-1] == EOT
    certified_load(db_session, feed, "released")
    later = now + timedelta(minutes=1)
    check(db_session, feed, later)
    assert EOT not in row_of(db_session, "syn_mon_failed", later).reasons


def test_the_reason_names_the_impact_and_the_teams_on_call_of_the_highest_level_sent(db_session):
    from sqlalchemy import text

    from tests.test_sla_teams import IMPACT, body, row, save, team

    l1 = team(db_session, "IT Operations L1", on_call="+44 7700 900101")
    head = team(db_session, "Operations Head", users=("dev-operator",))
    feed, _ = live_feed(db_session, "syn_mon_line")
    save(db_session, feed, body(("exceptions_over_tolerance", None, [
        row(1, 0, l1.team_id), row(2, 5, l1.team_id, impact=IMPACT), row(2, 5, head.team_id, impact=IMPACT)])))
    held = certified_load(db_session, feed, "held")
    moment = LoadRepository(db_session).get(held.id).finished_at
    check(db_session, feed, moment + timedelta(seconds=1))
    assert row_of(db_session, "syn_mon_line", moment + timedelta(seconds=1)).reasons[-1] == (
        "SLA Exceptions over tolerance, level 1. Impact: not stated. Team: IT Operations L1, on call: +44 7700 900101.")
    later = moment + timedelta(minutes=5)
    check(db_session, feed, later)
    assert row_of(db_session, "syn_mon_line", later).reasons[-1] == (
        f"SLA Exceptions over tolerance, level 2. Impact: {IMPACT} Team: IT Operations L1, on call: +44 7700 900101; "
        "Operations Head, on call: not set.")
    # a breach opened before 0059 (no team send) keeps 7.31's words
    old, _ = live_feed(db_session, "syn_mon_old_breach")
    config = save(db_session, old, body(("waiting_for_file", None, [row(1, 0, l1.team_id)]))).sla.id
    db_session.execute(text("INSERT INTO sla_breaches (feed_id, event, due_at, sla_config_id, breached_at, opened_at, detail) "
                            "VALUES (:f, 'late', :d, :c, :d, :d, 'Before 0059.')"),
                       {"f": old, "d": moment - timedelta(hours=1), "c": config})
    assert row_of(db_session, "syn_mon_old_breach", later).reasons[-1] == "SLA late open at level 0"
