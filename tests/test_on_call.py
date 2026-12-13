"""Phase 7.40, T3 (plan docs/plans/phase-7.40.md, assumptions 13 to 16): each Monitoring row with an open breach, a held load or
an open dependency wait carries what the person on call needs: the event, its impact at the current level, the team to call
now with its on-call number and group email, the next step (sla_event_types.next_step, seeded by 0060) and when the next
level goes and to whom. A row with nothing open has none. Read only; no model call. Clocks are injected."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select

from core.repositories.tables import ProposalLogEntry, SlaBreachRow
from core.steps.dependencies import gate, set_dependencies
from core.steps.monitoring import monitoring_for
from tests.configured import certified_load
from tests.conftest import dev_user_for
from tests.test_run_timeline import feed as registered
from tests.test_sla_check import check, live_feed
from tests.test_sla_teams import IMPACT, body, row, save, team

FIRST = "The desk prices from yesterday's file."
NEXT_STEP = "Open the Exception manager; ask the provider for a fresh file if the errors are theirs"
NOT_YET = "No team is on the ladder yet."


def on_call(session, feed, now):
    shown = monitoring_for(session, now=now)
    return next(r for r in shown.rows if r.feed_id == feed).on_call


def held_with_ladder(session, code):
    desk = team(session, "On-call desk", users=("dev-exceptions",), email="desk@amaze.example", on_call="+44 7700 900130")
    head = team(session, "On-call head", users=("dev-operator",), email="head@amaze.example")
    f, _ = live_feed(session, code)
    save(session, f, body(("exceptions_over_tolerance", None, [
        {**row(1, 0, desk.team_id, channels=["in_app", "sms"]), "impact": FIRST},
        row(2, 30, head.team_id, impact=IMPACT)])))
    load = certified_load(session, f, "held")
    return f, load


def test_each_part_of_the_line_from_a_configured_ladder_and_the_next_level_s_time(db_session):
    f, load = held_with_ladder(db_session, "syn_oncall_held")
    at = datetime.now(UTC) + timedelta(minutes=1)
    assert check(db_session, f, at).sent == 1
    breached = db_session.scalar(select(SlaBreachRow.breached_at).where(SlaBreachRow.feed_id == f))
    before = db_session.scalar(select(func.count()).select_from(ProposalLogEntry))
    (item,) = on_call(db_session, f, at + timedelta(minutes=1))
    assert (item.event, item.event_name, item.load_id, item.level, item.side) == (
        "exceptions_over_tolerance", "Exceptions over tolerance", load.id, 1, "receiver")
    assert item.impact == FIRST
    assert [(t.name, t.on_call, t.group_email) for t in item.teams] == [("On-call desk", "+44 7700 900130", "desk@amaze.example")]
    assert item.no_team is None
    assert item.next_step == NEXT_STEP
    assert (item.next_level.level, item.next_level.at, item.next_level.teams) == (2, breached + timedelta(minutes=30),
                                                                                  ["On-call head"])
    assert item.no_next is None
    assert db_session.scalar(select(func.count()).select_from(ProposalLogEntry)) == before  # no model call

    assert check(db_session, f, breached + timedelta(minutes=30)).sent == 1  # level 2 goes
    (item,) = on_call(db_session, f, breached + timedelta(minutes=31))
    assert (item.level, item.impact, [t.name for t in item.teams]) == (2, IMPACT, ["On-call head"])
    assert item.teams[0].on_call is None and item.teams[0].group_email == "head@amaze.example"
    assert item.next_level is None and item.no_next == "No further level."


def test_a_held_load_with_no_breach_yet_names_the_next_step_and_level_1(db_session):
    f, load = held_with_ladder(db_session, "syn_oncall_no_breach")
    (item,) = on_call(db_session, f, datetime.now(UTC) + timedelta(minutes=1))
    assert (item.event, item.load_id, item.breach_id, item.level) == ("exceptions_over_tolerance", load.id, None, None)
    assert item.teams == [] and item.no_team == NOT_YET and item.impact is None
    assert item.next_step == NEXT_STEP
    assert (item.next_level.level, item.next_level.at, item.next_level.teams) == (1, None, ["On-call desk"])


def test_an_open_dependency_wait_is_upstream_delayed(db_session):
    a, b = registered(db_session, "syn_oncall_a"), registered(db_session, "syn_oncall_b")
    from tests.configured import go_live

    go_live(db_session, b)
    set_dependencies(db_session, feed_id=b, depends_on=[a], user=dev_user_for("backend_team"))
    since = datetime.now(UTC) - timedelta(minutes=5)
    assert gate(db_session, feed_id=b, now=since, by="daily job") is not None
    (item,) = on_call(db_session, b, datetime.now(UTC))
    assert (item.event, item.since, item.breach_id, item.load_id) == ("upstream_delayed", since, None, None)
    assert item.next_step.startswith("Check the feed it waits for on Monitoring")
    assert item.no_team == NOT_YET and item.next_level is None and item.no_next == "No SLA ladder for this event."


def test_a_row_with_nothing_open_has_no_on_call_item(db_session):
    f, _ = live_feed(db_session, "syn_oncall_quiet")
    certified_load(db_session, f, "released")
    assert on_call(db_session, f, datetime.now(UTC) + timedelta(minutes=1)) == []
