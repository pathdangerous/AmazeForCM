"""Phase 7.24 T3: Monitoring, one row per registered feed (plan docs/plans/phase-7.24.md, assumptions 14 to 22). Read only.

Every delivery status and every severity rule comes from real rows: feeds with schedules, certified loads put on chosen
days, a breaking arrival, a failed pipeline run, a held load with exception groups. `FIXED` is a Monday at noon UTC; a
test that needs the database's own clock (pipeline runs, alerts and the exception world are written now) uses real_now().
"""

from __future__ import annotations

from datetime import UTC, date, datetime, time, timedelta

import pytest
from sqlalchemy import func, select

from core.domain.pipeline_run import PIPELINE_STAGES, PipelineStage
from core.domain.schedule import ScheduleInput
from core.repositories.feeds import FeedRepository
from core.repositories.impact_records import ImpactRecordRepository
from core.repositories.loads import LoadRepository
from core.repositories.pipeline_runs import PipelineRunRepository
from core.repositories.tables import DeliveryAlertRow, ProposalLogEntry
from core.steps.drift import DriftReport, record_drift_actions
from core.steps.feed_lifecycle import pause_feed
from core.steps.monitoring import (
    DateInFuture,
    MonitoringShown,
    NoRegisteredFeeds,
    monitoring_for,
    severity_of,
)
from core.steps.schedule import set_schedule
from tests.configured import VOLUME_RULE, certified_load, go_live, volume_csv
from tests.conftest import dev_user_for
from tests.onboarded import registered_feed
from tests.test_exception_fixes import a_held_load_with_three_kinds_of_group
from tests.test_exception_rerun import rerun, volume_template, waived
from tests.test_exceptions_view import HEADER, deliver, world  # noqa: F401 (world is a fixture)

FIXED = datetime(2026, 11, 30, 12, 0, tzinfo=UTC)  # a Monday
TODAY = FIXED.date()
DAILY = ScheduleInput(kind="recurring", frequency="daily", expected_time=time(6, 30), grace_minutes=120)
LATE_DAY = ScheduleInput(kind="recurring", frequency="daily", expected_time=time(14, 0), grace_minutes=120)
TUESDAYS = ScheduleInput(kind="recurring", frequency="weekly", weekday=1, expected_time=time(6, 30), grace_minutes=120)
ONE_TIME = ScheduleInput(kind="one_time")


def at(day: date, hour: int, minute: int = 0) -> datetime:
    return datetime.combine(day, time(hour, minute), tzinfo=UTC)


def real_now() -> datetime:
    return datetime.now(UTC) + timedelta(minutes=1)


def feed_with(session, code, schedule: ScheduleInput | None, loads=(), owner="dev-data-owner"):
    """A registered feed with `schedule` (None: never set) and certified loads [(received_at, 'released' | 'held')]."""
    feed = FeedRepository(session).create_candidate(code=code, name=code.replace("_", " ").capitalize())
    registered_feed(session, feed.id, owner_id=owner, scheduled=False)
    if schedule is not None:
        set_schedule(session, feed_id=feed.id, schedule=schedule, user=dev_user_for("backend_team"))
    for received_at, status in loads:
        certified_load(session, feed.id, status, rows=10, received_at=received_at)
    return feed


def shown(session, day=None, now=FIXED) -> MonitoringShown:
    answer = monitoring_for(session, day=day, now=now)
    assert isinstance(answer, MonitoringShown), answer
    return answer


def row_of(answer: MonitoringShown, code: str):
    return next(r for r in answer.rows if r.feed_code == code)


# ---------------------------------------------------------------- severity, the rules alone


@pytest.mark.parametrize("delivery, held, breaking, groups, failed, expected", [
    ("on_time", False, False, 0, False, "green"),
    ("awaited", False, False, 0, False, "green"),
    ("not_due", False, False, 0, False, "green"),
    ("not_scheduled", False, False, 0, False, "green"),
    ("one_time", False, False, 0, False, "green"),
    ("unexpected", False, False, 0, False, "green"),
    ("missing", False, False, 0, False, "red"),
    ("on_time", True, False, 0, False, "red"),
    ("on_time", True, True, 0, False, "red"),
    ("late", False, False, 0, False, "amber"),
    ("on_time", False, False, 2, False, "amber"),
    ("on_time", False, False, 0, True, "amber"),
    ("late", True, False, 3, True, "red"),  # red wins over amber, and every reason is kept
])
def test_severity_is_red_for_missing_held_or_breaking_amber_for_late_open_or_failed_else_green(
        delivery, held, breaking, groups, failed, expected):
    severity, reasons = severity_of(delivery, late_minutes=90 if delivery == "late" else None, latest_held=held,
                                    breaking_drift=breaking, open_groups=groups, pipeline_failed=failed)
    assert severity == expected
    assert bool(reasons) == (expected != "green")


def test_the_reasons_are_in_words_red_first():
    severity, reasons = severity_of("late", late_minutes=90, latest_held=True, breaking_drift=False, open_groups=3,
                                    pipeline_failed=True)
    assert severity == "red" and reasons == ["Latest load held", "Delivery late by 90 minutes",
                                             "3 open exception groups", "Last pipeline run failed"]
    assert severity_of("missing", late_minutes=None, latest_held=True, breaking_drift=True, open_groups=0,
                       pipeline_failed=False)[1] == ["Delivery missing", "Breaking structure change: load held"]


# ---------------------------------------------------------------- today's delivery status, one feed each


def test_every_delivery_status_comes_from_real_rows(db_session):
    s = db_session
    feed_with(s, "syn_on_time", DAILY, [(at(TODAY - timedelta(days=1), 6, 45), "released"), (at(TODAY, 6, 45), "released")])
    feed_with(s, "syn_late", DAILY, [(at(TODAY - timedelta(days=1), 6, 45), "released"), (at(TODAY, 10, 0), "released")])
    feed_with(s, "syn_missing", DAILY, [(at(TODAY - timedelta(days=1), 6, 45), "released")])
    feed_with(s, "syn_awaited", LATE_DAY, [(at(TODAY - timedelta(days=1), 14, 10), "released")])
    feed_with(s, "syn_unexpected", TUESDAYS, [(at(date(2026, 11, 24), 6, 40), "released"), (at(TODAY, 7, 0), "released")])
    feed_with(s, "syn_not_due", TUESDAYS, [(at(date(2026, 11, 24), 6, 40), "released")])
    feed_with(s, "syn_not_scheduled", None, [(at(TODAY, 7, 0), "released")])
    feed_with(s, "syn_one_time", ONE_TIME, [(at(TODAY - timedelta(days=3), 7, 0), "released")])
    answer = shown(s)
    status = {r.feed_code: (r.delivery.status, r.delivery.late_minutes) for r in answer.rows}
    assert status == {
        "syn_on_time": ("on_time", None), "syn_late": ("late", 90), "syn_missing": ("missing", None),
        "syn_awaited": ("awaited", None), "syn_unexpected": ("unexpected", None), "syn_not_due": ("not_due", None),
        "syn_not_scheduled": ("not_scheduled", None), "syn_one_time": ("one_time", None)}
    assert {r.feed_code: r.schedule_kind for r in answer.rows} == {
        "syn_on_time": "recurring", "syn_late": "recurring", "syn_missing": "recurring", "syn_awaited": "recurring",
        "syn_unexpected": "recurring", "syn_not_due": "recurring", "syn_not_scheduled": "not_set", "syn_one_time": "one_time"}
    assert {r.feed_code: r.severity for r in answer.rows} == {
        "syn_on_time": "green", "syn_late": "amber", "syn_missing": "red", "syn_awaited": "green", "syn_unexpected": "green",
        "syn_not_due": "green", "syn_not_scheduled": "green", "syn_one_time": "green"}
    assert row_of(answer, "syn_on_time").next_expected == at(TODAY + timedelta(days=1), 6, 30)
    assert row_of(answer, "syn_awaited").next_expected == at(TODAY, 14, 0)
    assert row_of(answer, "syn_one_time").next_expected is None and row_of(answer, "syn_not_scheduled").next_expected is None
    assert row_of(answer, "syn_unexpected").delivery.unexpected_loads == 1


def test_the_rows_are_sorted_red_then_amber_then_green_and_counted(db_session):
    s = db_session
    feed_with(s, "syn_b_green", DAILY, [(at(TODAY, 6, 45), "released")])
    feed_with(s, "syn_a_green", DAILY, [(at(TODAY, 6, 45), "released")])
    feed_with(s, "syn_late", DAILY, [(at(TODAY, 10, 0), "released")])
    feed_with(s, "syn_missing", DAILY, [(at(TODAY - timedelta(days=1), 6, 45), "released")])
    answer = shown(s)
    assert [(r.severity, r.feed_code) for r in answer.rows] == [
        ("red", "syn_missing"), ("amber", "syn_late"), ("green", "syn_a_green"), ("green", "syn_b_green")]
    assert answer.counts.model_dump() == {"red": 1, "amber": 1, "green": 2}
    assert (answer.date, answer.is_today, answer.as_of) == (TODAY, True, FIXED)


# ---------------------------------------------------------------- the last load, held loads, drift, pipeline


def test_the_last_load_and_a_held_latest_load_make_the_feed_red(db_session):
    s = db_session
    feed_with(s, "syn_held", DAILY, [(at(TODAY - timedelta(days=1), 6, 45), "released"), (at(TODAY, 6, 45), "held")])
    row = row_of(shown(s), "syn_held")
    assert row.delivery.status == "on_time"
    assert (row.last_load.status, row.last_load.rows, row.last_load.trust_score, row.last_load.received_at) == (
        "held", 10, 50.0, at(TODAY, 6, 45))
    assert (row.held_loads, row.severity, row.breaking_drift) == (1, "red", False)
    assert row.reasons == ["Latest load held", "1 open exception group"]  # the held load's own flagged group is open too


def test_a_breaking_arrival_is_breaking_drift_and_red(db_session):
    s = db_session
    feed = feed_with(s, "syn_breaking", DAILY, [(at(TODAY - timedelta(days=1), 6, 45), "released")])
    load = LoadRepository(s).create(feed_id=feed.id, file_ref="raw/x.csv", purpose="scheduled", go_live_id=go_live(s, feed.id).id,
                                    received_at=at(TODAY, 6, 45))
    LoadRepository(s).record_arrival(load.id, outcome="breaking_held", content_sha256=None, detail={"reason": "px is missing"})
    row = row_of(shown(s), "syn_breaking")
    assert (row.breaking_drift, row.severity, row.held_loads) == (True, "red", 1)
    assert row.reasons == ["Breaking structure change: load held"]
    assert row.last_load.status == "held" and row.last_load.trust_score is None


def test_an_older_held_load_with_a_later_release_is_open_exceptions_not_red(db_session):
    s = db_session
    feed_with(s, "syn_older_held", DAILY, [(at(TODAY - timedelta(days=2), 6, 45), "held"), (at(TODAY, 6, 45), "released")])
    row = row_of(shown(s), "syn_older_held")
    assert (row.held_loads, row.severity, row.open_exception_groups) == (1, "amber", 1)  # one flagged group of the held load
    assert row.reasons == ["1 open exception group"]


def test_a_failed_pipeline_run_is_amber_and_the_last_run_is_the_latest(db_session):
    s = db_session
    feed = feed_with(s, "syn_pipeline", None, [])
    stages = [PipelineStage(stage="commit", status="passed", log=["ok"]), PipelineStage(stage="sql_parse", status="failed", log=["bad"]),
              PipelineStage(stage="rule_check", status="skipped", log=[]), PipelineStage(stage="test_load", status="skipped", log=[])]
    assert tuple(st.stage for st in stages) == PIPELINE_STAGES
    PipelineRunRepository(s).add(feed_id=feed.id, code_sha256="c" * 64, commit_hash="ab" * 20, commit_created=True, stages=stages,
                                 outcome="failed_at_sql_parse", run_by="dev-operator")
    row = row_of(shown(s, now=real_now()), "syn_pipeline")
    assert row.pipeline.outcome == "failed_at_sql_parse" and row.pipeline.run_by == "dev-operator"
    assert (row.severity, row.reasons) == ("amber", ["Last pipeline run failed"])
    assert row_of(shown(s, now=FIXED - timedelta(days=400)), "syn_pipeline").pipeline is None  # no run before then: none, no alarm


def test_open_exception_groups_and_consumers_come_from_the_exception_manager_and_impact(world):  # noqa: F811
    held = a_held_load_with_three_kinds_of_group(world)
    clean = HEADER + "".join(f"int-{n},2026-11-03,5\n" for n in range(10, 16))  # every rule passes
    assert deliver(world, clean).status == "released"  # a later released load: the feed is not red
    row = row_of(shown(world.session, now=real_now()), "syn_exceptions")
    assert (row.held_loads, row.open_exception_groups, row.severity, row.consumers) == (1, 3, "amber", 0)
    assert row.owner_id == "dev-data-owner" and row.feed_id == held.feed_id
    assert "3 open exception groups" in row.reasons


def test_a_released_rerun_leaves_no_held_load_and_no_open_group(world):  # noqa: F811
    held = deliver(world, volume_csv(10, 2))
    volume_template(world)
    waived(world, held.id, VOLUME_RULE)
    rerun(world, held)
    row = row_of(shown(world.session, now=real_now()), "syn_exceptions")
    assert (row.held_loads, row.open_exception_groups) == (0, 0)
    assert row.last_load.status == "released"


def test_open_drift_findings_are_the_pending_actions_of_the_latest_drifted_delivery_and_are_not_coloured(db_session):
    s = db_session
    report = DriftReport(new_columns=["extra_a", "extra_b"])
    feed = feed_with(s, "syn_drift", DAILY, [(at(TODAY - timedelta(days=1), 6, 45), "released")])
    load = certified_load(s, feed.id, "released", rows=10, received_at=at(TODAY, 6, 45),
                          arrival_detail={"drift": report.model_dump(mode="json")})
    made = record_drift_actions(s, feed_id=feed.id, load_id=load.id, report=report)
    assert made
    row = row_of(shown(s), "syn_drift")
    assert (row.open_drift_findings, row.severity, row.breaking_drift) == (len(made), "green", False)
    assert row_of(shown(s, day=date(2026, 11, 29)), "syn_drift").open_drift_findings == 0  # that delivery came later


# ---------------------------------------------------------------- a day in the past, the typed answers


def test_a_past_day_shows_that_days_delivery_and_the_loads_up_to_its_end(db_session):
    s = db_session
    feed_with(s, "syn_history", DAILY, [(at(date(2026, 11, 27), 6, 45), "released"), (at(date(2026, 11, 29), 10, 30), "held")])
    friday = shown(s, day=date(2026, 11, 27))
    saturday = shown(s, day=date(2026, 11, 28))
    sunday = shown(s, day=date(2026, 11, 29))
    today = shown(s)
    f, sa, su, to = (row_of(a, "syn_history") for a in (friday, saturday, sunday, today))
    assert (f.delivery.status, f.severity, friday.is_today, friday.as_of) == ("on_time", "green", False, at(date(2026, 11, 28), 0))
    assert (sa.delivery.status, sa.severity, sa.last_load.received_at) == ("missing", "red", at(date(2026, 11, 27), 6, 45))
    assert (su.delivery.status, su.delivery.late_minutes, su.severity, su.held_loads) == ("late", 120, "red", 1)
    assert (to.delivery.status, to.severity, to.held_loads) == ("missing", "red", 1)
    assert saturday.history_note and "as they stand now" in saturday.history_note and today.history_note is None


def test_a_date_in_the_future_and_no_registered_feed_are_typed_answers(db_session):
    none = monitoring_for(db_session, day=None, now=FIXED)
    assert isinstance(none, NoRegisteredFeeds)
    feed_with(db_session, "syn_one", DAILY, [(at(TODAY, 6, 45), "released")])
    future = monitoring_for(db_session, day=date(2026, 12, 1), now=FIXED)
    assert isinstance(future, DateInFuture) and (future.date, future.today) == (date(2026, 12, 1), TODAY)


def test_a_paused_feed_is_not_listed(db_session):
    feed = feed_with(db_session, "syn_paused", DAILY, [(at(TODAY, 6, 45), "released")])
    feed_with(db_session, "syn_live", DAILY, [(at(TODAY, 6, 45), "released")])
    pause_feed(db_session, feed_id=feed.id, user=dev_user_for("operations"), reason="The source is being replaced.")
    assert {r.feed_code for r in shown(db_session).rows} == {"syn_live"}


# ---------------------------------------------------------------- the recent alerts


def test_recent_alerts_are_the_missing_deliveries_held_loads_and_impact_notices_newest_first_at_most_twenty(db_session):
    s = db_session
    feed = feed_with(s, "syn_alerts", DAILY, [(at(TODAY - timedelta(days=1), 6, 45), "held")])
    s.add(DeliveryAlertRow(feed_id=feed.id, due_at=at(TODAY, 6, 30), schedule_version=1))
    s.flush()
    repo = ImpactRecordRepository(s)
    repo.add_once(change_key="k-code", kind="new_code_version", feed_id=feed.id, feed_code="syn_alerts", product_code="p",
                  severity="changed", approved_by="dev-data-owner", summary="Code version 2 changed rules.", detail={})
    for kind in ("load_held", "delivery_missing"):  # the same events as the two above: not listed twice
        repo.add_once(change_key=f"k-{kind}", kind=kind, feed_id=feed.id, feed_code="syn_alerts", product_code="p",
                      severity="changed", approved_by="system", summary=f"{kind} summary", detail={})
    alerts = shown(s, now=real_now()).alerts
    assert [a.kind for a in alerts] == ["impact", "delivery_missing", "load_held"]
    assert alerts[0].text == "Code version 2 changed rules." and alerts[0].feed_code == "syn_alerts"
    assert "6:30" in alerts[1].text or "06:30" in alerts[1].text
    assert alerts[2].text.startswith("Load held: syn_alerts") and alerts[2].at == at(TODAY - timedelta(days=1), 6, 45)
    assert [a.at for a in alerts] == sorted((a.at for a in alerts), reverse=True)
    for n in range(25):
        repo.add_once(change_key=f"many-{n}", kind="schedule_changed", feed_id=feed.id, feed_code="syn_alerts", product_code="p",
                      severity="informational", approved_by="dev-data-owner", summary=f"Change {n}.", detail={})
    assert len(shown(s, now=real_now()).alerts) == 20


def test_monitoring_writes_nothing_and_calls_no_model(db_session):
    feed_with(db_session, "syn_quiet", DAILY, [(at(TODAY, 6, 45), "released")])
    calls = db_session.scalar(select(func.count()).select_from(ProposalLogEntry))
    before = db_session.scalar(select(func.count()).select_from(DeliveryAlertRow))
    shown(db_session)
    shown(db_session, day=date(2026, 11, 28))
    assert db_session.scalar(select(func.count()).select_from(ProposalLogEntry)) == calls
    assert db_session.scalar(select(func.count()).select_from(DeliveryAlertRow)) == before
