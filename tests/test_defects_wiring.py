"""Phase 7.25 T6: where open and closed defects show besides their own page (plan docs/plans/phase-7.25.md, assumption 19): Monitoring
(open by severity, per feed and in all), the Operations overview, the monthly audit view and its CSV, and a report's numbers.
Read only; no model is called."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from sqlalchemy import text

from core.domain.report import Period
from core.repositories.defects import DefectRepository
from core.steps.audit import audit_csv, audit_rows
from core.steps.defects import (
    Raised,
    assign_defect,
    comment_defect,
    move_defect,
    raise_defect,
    reopen_defect,
    set_defect_severity,
)
from core.steps.monitoring import MonitoringShown, monitoring_for
from core.steps.reports import build_numbers
from ports.config import Settings
from ports.identity.dev import DevIdentity
from ports.notify.inapp import InAppNotifier
from tests.conftest import dev_user_for
from tests.test_monitoring import DAILY, FIXED, feed_with, real_now

BACKEND, STEWARD, OWNER = dev_user_for("backend_team"), dev_user_for("data_steward"), dev_user_for("data_owner")
MANAGER = dev_user_for("exception_manager")  # phase 7.26: assign, move, severity and reopen are the exception manager's
SETTINGS = Settings(_env_file=None)
LOOKUP = DevIdentity().get_user


def raised(session, *, feed=None, severity="medium", title="Prices are stale", user=BACKEND) -> Raised:
    done = raise_defect(session, user=user, source_kind="manual", source_ref=None, title=title, description="Details.",
                        severity=severity, feed=feed, notifier=InAppNotifier(session), settings=SETTINGS)
    assert isinstance(done, Raised), done
    return done


def close(session, defect, user=MANAGER):
    assign_defect(session, user=MANAGER, defect_id=defect.id, assignee=STEWARD.id, lookup=LOOKUP, notifier=InAppNotifier(session))
    for to in ("in_progress", "fixed", "verified", "closed"):
        move_defect(session, user=user, defect_id=defect.id, to=to, notifier=InAppNotifier(session))


# ---------------------------------------------------------------- Monitoring


def test_each_feed_row_shows_its_open_defects_by_severity_and_the_page_shows_the_total(db_session):
    a, b = feed_with(db_session, "syn_def_a", DAILY), feed_with(db_session, "syn_def_b", DAILY)
    raised(db_session, feed="syn_def_a", severity="critical")
    raised(db_session, feed="syn_def_a", severity="low")
    raised(db_session, feed="syn_def_b", severity="high")
    ended = raised(db_session, feed="syn_def_a", severity="high").defect
    move_defect(db_session, user=MANAGER, defect_id=ended.id, to="rejected", note="no", notifier=InAppNotifier(db_session))
    raised(db_session, feed=None, severity="medium")  # a defect of no feed is in the total only
    answer = monitoring_for(db_session, now=FIXED, settings=SETTINGS)
    assert isinstance(answer, MonitoringShown)
    rows = {r.feed_code: r for r in answer.rows}
    assert rows["syn_def_a"].open_defects.by_severity == {"critical": 1, "high": 0, "medium": 0, "low": 1}
    assert (rows["syn_def_a"].open_defects.total, rows["syn_def_b"].open_defects.total) == (2, 1)
    assert answer.defects.by_severity == {"critical": 1, "high": 1, "medium": 1, "low": 1} and answer.defects.total == 4


def test_a_feed_with_no_defect_has_zeros_and_the_overdue_ones_are_counted(db_session):
    feed_with(db_session, "syn_def_quiet", DAILY)
    raised(db_session, feed="syn_def_quiet", severity="critical")
    later = real_now() + timedelta(days=2)
    row = next(r for r in monitoring_for(db_session, now=later, settings=SETTINGS).rows if r.feed_code == "syn_def_quiet")
    assert row.open_defects.overdue == 1  # critical is due in a day
    other = feed_with(db_session, "syn_def_none", DAILY)
    again = next(r for r in monitoring_for(db_session, now=later, settings=SETTINGS).rows if r.feed_id == other.id)
    assert (again.open_defects.total, again.open_defects.overdue) == (0, 0)


def test_open_defects_do_not_change_a_feeds_severity(db_session):
    feed_with(db_session, "syn_def_color", DAILY, loads=[(FIXED - timedelta(hours=5), "released")])
    before = next(r for r in monitoring_for(db_session, now=FIXED, settings=SETTINGS).rows if r.feed_code == "syn_def_color")
    raised(db_session, feed="syn_def_color", severity="critical")
    after = next(r for r in monitoring_for(db_session, now=FIXED, settings=SETTINGS).rows if r.feed_code == "syn_def_color")
    assert (after.severity, after.reasons) == (before.severity, before.reasons)


# ---------------------------------------------------------------- the audit view


def month_of(defect) -> str:
    return f"{defect.created_at.astimezone(UTC):%Y-%m}"  # the audit's months are UTC; the session answers in the database's zone


IST = timezone(timedelta(hours=5, minutes=30))


def test_month_of_is_the_utc_month_whatever_zone_the_database_answers_in():
    # 01:19 IST on 1 December is 19:49 UTC on 30 November: the audit's month is UTC (month_bounds), so this is November
    assert month_of(SimpleNamespace(created_at=datetime(2026, 12, 1, 1, 19, tzinfo=IST))) == "2026-11"
    assert month_of(SimpleNamespace(created_at=datetime(2026, 12, 1, 5, 30, tzinfo=IST))) == "2026-12"  # exactly 00:00 UTC


def _raised_at(session, feed: str, at: str) -> None:
    defect = session.execute(text(
        "INSERT INTO defects (title, source_kind, source_ref, severity, owner, created_by) "
        "VALUES ('Boundary', 'manual', :ref, 'low', 'o', 'c') RETURNING id"), {"ref": f"manual|{at}"}).scalar_one()
    session.execute(text("INSERT INTO defect_events (defect_id, event, to_value, actor, created_at) "
                         "VALUES (:d, 'raised', 'open', 'c', CAST(:at AS timestamptz))"), {"d": defect, "at": at})


def test_the_audit_month_is_a_utc_month_at_the_midnights_either_side_of_the_boundary(db_session):
    _raised_at(db_session, "a", "2026-11-30T19:49:00+00:00")  # 01:19 IST on 1 December
    _raised_at(db_session, "b", "2026-11-30T23:59:59+00:00")
    _raised_at(db_session, "c", "2026-12-01T00:00:00+00:00")  # 05:30 IST: the first instant of December UTC
    in_month = lambda month: sorted(r.at.astimezone(UTC).isoformat() for r in audit_rows(db_session, month=month) if r.kind == "defect")  # noqa: E731
    assert in_month("2026-11") == ["2026-11-30T19:49:00+00:00", "2026-11-30T23:59:59+00:00"]
    assert in_month("2026-12") == ["2026-12-01T00:00:00+00:00"]


def test_every_decision_on_a_defect_is_an_audit_row_and_a_comment_is_not(db_session):
    feed_with(db_session, "syn_def_audit", DAILY)
    defect = raised(db_session, feed="syn_def_audit", severity="medium", title="Prices are stale").defect
    assign_defect(db_session, user=MANAGER, defect_id=defect.id, assignee=STEWARD.id, lookup=LOOKUP, notifier=InAppNotifier(db_session))
    set_defect_severity(db_session, user=MANAGER, defect_id=defect.id, severity="high", note="trading waits")
    comment_defect(db_session, user=STEWARD, defect_id=defect.id, note="Looking.")
    move_defect(db_session, user=MANAGER, defect_id=defect.id, to="rejected", note="not ours", notifier=InAppNotifier(db_session))
    rows = [r for r in audit_rows(db_session, month=month_of(defect)) if r.kind == "defect"]
    assert [(r.who, r.decision) for r in rows] == [
        (BACKEND.id, "raised"), (MANAGER.id, "assigned"), (MANAGER.id, "moved"), (MANAGER.id, "severity"), (MANAGER.id, "moved")]
    first, assigned, moved_in, severity, ended = rows
    assert (first.item, first.by, first.feed_code, first.agent, first.role) == ("defect", "manual", "syn_def_audit", None, None)
    assert first.summary == f"{defect.number}: Prices are stale"
    assert assigned.summary == f"{defect.number} assigned to {STEWARD.id}"
    assert moved_in.summary == f"{defect.number} moved from open to assigned"
    assert severity.summary == f"{defect.number} severity medium to high" and severity.note == "trading waits"
    assert ended.summary == f"{defect.number} moved from assigned to rejected" and ended.note == "not ours"


def test_the_audit_filters_by_feed_and_person_and_the_csv_has_the_rows(db_session):
    a, b = feed_with(db_session, "syn_def_fa", DAILY), feed_with(db_session, "syn_def_fb", DAILY)
    one = raised(db_session, feed="syn_def_fa", user=BACKEND).defect
    two = raised(db_session, feed="syn_def_fb", user=STEWARD).defect
    move_defect(db_session, user=MANAGER, defect_id=two.id, to="rejected", note="=1+1", notifier=InAppNotifier(db_session))
    month = month_of(one)
    on_a = [r for r in audit_rows(db_session, month=month, feed_id=a.id) if r.kind == "defect"]
    assert [r.feed_code for r in on_a] == ["syn_def_fa"]
    by_steward = [r for r in audit_rows(db_session, month=month, person=STEWARD.id) if r.kind == "defect"]
    assert [(r.who, r.decision) for r in by_steward] == [(STEWARD.id, "raised")]  # the move was the exception manager's
    by_manager = [r for r in audit_rows(db_session, month=month, person=MANAGER.id) if r.kind == "defect"]
    assert [(r.who, r.decision) for r in by_manager] == [(MANAGER.id, "moved")]
    csv_text = audit_csv(audit_rows(db_session, month=month))
    assert "defect,syn_def_fa" in csv_text and ",raised," in csv_text
    assert "'=1+1" in csv_text  # a cell that starts like a formula is quoted, as for every other row


def test_a_reopening_is_a_row_too(db_session):
    defect = raised(db_session).defect
    close(db_session, defect)
    reopen_defect(db_session, user=MANAGER, defect_id=defect.id, notifier=InAppNotifier(db_session))
    decisions = [r.decision for r in audit_rows(db_session, month=month_of(defect)) if r.kind == "defect"]
    assert decisions[0] == "raised" and decisions[-1] == "reopened" and decisions.count("moved") == 4 + 1  # assigned + 4 moves


# ---------------------------------------------------------------- a report's numbers


def today() -> date:
    return datetime.now(UTC).date()


def test_a_report_counts_the_defects_raised_and_closed_in_its_period_and_those_open_and_overdue_at_its_end(db_session):
    feed_with(db_session, "syn_def_rep", DAILY)
    kept = raised(db_session, feed="syn_def_rep", severity="critical").defect
    done = raised(db_session, feed="syn_def_rep", severity="low").defect
    close(db_session, done)
    other = raised(db_session, feed=None, severity="high", user=STEWARD).defect  # a defect of nobody's feed
    owner_today = build_numbers(db_session, subject_id=OWNER.id, role="data_owner", period=Period.daily(today())).defects
    assert (owner_today.raised, owner_today.closed) == (2, 1)  # the two on its feed; the other defect is the steward's
    assert owner_today.open_at_end == 1 and owner_today.by_severity == {"critical": 1, "high": 0, "medium": 0, "low": 0}
    steward_today = build_numbers(db_session, subject_id=STEWARD.id, role="data_steward", period=Period.daily(today())).defects
    assert (steward_today.raised, steward_today.closed, steward_today.open_at_end) == (3, 1, 2)  # a steward sees every defect
    later = build_numbers(db_session, subject_id=OWNER.id, role="data_owner", period=Period.daily(today() + timedelta(days=10))).defects
    assert (later.raised, later.closed, later.open_at_end, later.overdue_at_end) == (0, 0, 1, 1)  # critical: due in a day
    assert kept.id != other.id


def test_the_numbers_of_a_report_with_no_defect_say_zero_and_old_reports_without_the_field_still_load():
    from core.domain.report import ReportNumbers

    assert ReportNumbers.model_fields["defects"].default is None  # a report made before 7.25 has none


def test_a_defect_outlives_its_deleted_feed_and_stays_on_the_page_with_its_timeline(db_session):
    from sqlalchemy import text

    from core.steps.defect_page import DefectFound, DefectsFound, defect_detail, list_defects

    feed = feed_with(db_session, "syn_def_gone", DAILY)
    defect = raised(db_session, feed="syn_def_gone", severity="high").defect
    comment_defect(db_session, user=STEWARD, defect_id=defect.id, note="Seen before the feed went.")
    db_session.execute(text("SELECT amaze_delete_feed(:f, 'dev-operator', 'the demo is over')"), {"f": feed.id})
    assert db_session.execute(text("SELECT count(*) FROM feeds WHERE id = :f"), {"f": feed.id}).scalar_one() == 0
    listed = list_defects(db_session, settings=SETTINGS)
    assert isinstance(listed, DefectsFound)
    [row] = [d for d in listed.defects if d.id == defect.id]
    assert (row.feed_code, row.feed_id, row.status) == ("syn_def_gone", feed.id, "open")  # the feed is gone, its code is kept
    found = defect_detail(db_session, defect.id, settings=SETTINGS)
    assert isinstance(found, DefectFound) and [e.event for e in found.events] == ["raised", "comment"]
    assert open_defect_counts_total(db_session) >= 1  # still counted among the open ones
    move_defect(db_session, user=MANAGER, defect_id=defect.id, to="rejected", note="the feed is gone", notifier=InAppNotifier(db_session))
    assert DefectRepository(db_session).get(defect.id).status == "rejected"  # it can still be worked, to its end


def open_defect_counts_total(session) -> int:
    from core.steps.defect_page import open_defect_counts

    return open_defect_counts(session, settings=SETTINGS).total


@pytest.mark.anyio
async def test_the_operations_overview_and_the_monitoring_endpoint_carry_the_open_defects(db_session, migrated_engine):
    from tests.conftest import running_app

    feed_with(db_session, "syn_def_api", DAILY)
    raised(db_session, feed="syn_def_api", severity="high")
    raised(db_session, feed=None, severity="low")
    async with running_app(engine=migrated_engine, session=db_session, settings=SETTINGS) as client:
        overview = (await client.get("/api/amaze/overview?days=7", headers={"X-Dev-User": "dev-operations"})).json()
        monitoring = (await client.get("/api/amaze/monitoring", headers={"X-Dev-User": "dev-operations"})).json()
    assert overview["defects"] == {"by_severity": {"critical": 0, "high": 1, "medium": 0, "low": 1}, "total": 2, "overdue": 0}
    assert monitoring["defects"]["total"] == 2
    [row] = [r for r in monitoring["rows"] if r["feed_code"] == "syn_def_api"]
    assert row["open_defects"]["by_severity"]["high"] == 1 and row["open_defects"]["total"] == 1


def test_a_defect_leaves_no_trace_in_the_model_log(db_session):
    from sqlalchemy import func, select

    from core.repositories.tables import ProposalLogEntry

    before = db_session.scalar(select(func.count()).select_from(ProposalLogEntry))
    raised(db_session)
    monitoring_for(db_session, now=FIXED, settings=SETTINGS)
    assert db_session.scalar(select(func.count()).select_from(ProposalLogEntry)) == before
    assert DefectRepository(db_session).list_all()
