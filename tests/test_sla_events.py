"""Phase 7.39, T2 (plan docs/plans/phase-7.39.md, section 3 and assumptions 1 to 4): the event catalogue, and each event from
its own signal and no other. The most specific event wins; a breach opens only if the feed's SLA configures that event;
success is logged only (never a breach, never a send). `now` is injected; no model call."""

from __future__ import annotations

import hashlib
from datetime import UTC, datetime, timedelta

import pytest
from pydantic import ValidationError
from sqlalchemy import func, select, text
from sqlalchemy.exc import DBAPIError

from core.domain.load import LoadStageDraft
from core.domain.sla import CATALOGUE, SlaTableInput
from core.domain.teams import TeamInput
from core.engine.run import EMPTY_FILE_MESSAGE
from core.repositories.dependencies import DependencyRepository
from core.repositories.feeds import FeedRepository
from core.repositories.loads import LoadRepository
from core.repositories.rule_errors import RuleErrorRepository
from core.repositories.sla import SlaRepository
from core.repositories.tables import EscalationSendRow, ProposalLogEntry, SlaBreachRow
from core.repositories.teams import TeamRepository
from core.steps.dependencies import set_dependencies
from ports.notify.inapp import InAppNotifier, NotificationRow
from tests.configured import certified_load, go_live
from tests.onboarded import registered_feed
from tests.test_dependency_waits import TEAM, feed_a
from tests.test_sla_check import GRACE, NOW, gone_live_at, next_due

OUTCOME = ("wrong_format", "empty_file", "exceptions_over_tolerance", "load_failed")
ALL = ("waiting_for_file", "upstream_delayed", "running_long", *OUTCOME)


def a_team(session, name: str = "Ops desk", users=("dev-exceptions",)):
    return TeamRepository(session).add_version(team=TeamInput(name=name, side="receiver", users=list(users)),
                                               decided_by="dev-backend-team")


def table(team_id, events=ALL) -> SlaTableInput:
    return SlaTableInput.model_validate({"events": [
        {"event": e, "sla_minutes": 30 if e == "running_long" else None,
         "ladder": [{"level": 1, "after": 0, "team_id": str(team_id)}]} for e in events]})


def table_feed(session, code: str, events=ALL, *, live_at: datetime | None = None):
    feed = FeedRepository(session).create_candidate(code=code, name=code)
    registered_feed(session, feed.id)
    with gone_live_at(live_at):
        gl = go_live(session, feed.id)
    team = a_team(session, f"Desk {code}")
    SlaRepository(session).add_version(feed_id=feed.id, sla=table(team.team_id, events), decided_by="dev-backend-team")
    return feed.id, gl


def check(session, feed, now):
    from core.steps.sla_check import check_feed

    return check_feed(session, feed_id=feed, now=now, notifier=InAppNotifier(session))


def events_of(session, feed) -> list[str]:
    return list(session.scalars(select(SlaBreachRow.event).where(SlaBreachRow.feed_id == feed).order_by(SlaBreachRow.event)))


def sends(session, feed) -> int:
    return session.scalar(select(func.count()).select_from(EscalationSendRow).where(EscalationSendRow.feed_id == feed))


def told(session, subject: str) -> int:
    return session.scalar(select(func.count()).select_from(NotificationRow).where(
        NotificationRow.recipient == "dev-exceptions", NotificationRow.subject == subject))


# ---------------------------------------------------------------- the loads, each reached the way the database allows


def _received(session, feed, gl):
    repo = LoadRepository(session)
    load = repo.create(feed_id=feed, file_ref=f"local://raw/{feed}/x.csv", purpose="scheduled", go_live_id=gl.id)
    return repo, load


def breaking(session, feed, gl):
    repo, load = _received(session, feed, gl)
    return repo.record_arrival(load.id, outcome="breaking_held", detail={"missing": ["px"]},
                               content_sha256=hashlib.sha256(load.id.bytes).hexdigest())


def failed(message: str):
    def make(session, feed, gl):
        repo, load = _received(session, feed, gl)
        repo.record_arrival(load.id, outcome="on_time_complete", detail={},
                            content_sha256=hashlib.sha256(load.id.bytes).hexdigest())
        now = datetime.now(UTC)
        repo.record_stages(load.id, [LoadStageDraft(stage="raw", outcome="failed_rolled_back", rows_in=0, rows_out=0,
                                                    detail={}, started_at=now, finished_at=now)])
        return repo.finish(load.id, status="failed_rolled_back", failed_stage="raw", failure=message)
    return make


def held_below_threshold(session, feed, _gl):
    return certified_load(session, feed, "held")


def held_by_rule_error(session, feed, gl):
    """Held by certification with a rule error (7.33b): the error is written while the load is received, as the engine does."""
    from decimal import Decimal

    from core.domain.load import STAGES, StandardRecordDraft
    from core.repositories.certifications import LoadCertificationRepository
    from core.repositories.standard_records import StandardRecordRepository

    repo, load = _received(session, feed, gl)
    repo.record_arrival(load.id, outcome="on_time_complete", detail={}, content_sha256=hashlib.sha256(load.id.bytes).hexdigest())
    RuleErrorRepository(session).add_many(feed_id=feed, load_id=load.id, errors=[
        {"rule_key": "broken", "error": "no_such_column", "at": datetime.now(UTC).isoformat()}])
    StandardRecordRepository(session).add_many(load_id=load.id, feed_id=feed, records=[
        StandardRecordDraft(row_number=1, values={}, flags=[])])
    now = datetime.now(UTC)
    repo.record_stages(load.id, [LoadStageDraft(stage=name, outcome="stage_completed", rows_in=1, rows_out=1, detail={},
                                                started_at=now, finished_at=now) for name in STAGES])
    repo.finish(load.id, status="loaded")
    LoadCertificationRepository(session).add(load_id=load.id, feed_id=feed, rows=1, flagged_rows=0, trust_score=Decimal("100.0"),
                                             threshold=Decimal("90"), outcome="held_consumers_warned")
    return repo.set_status(load.id, "held")


def released(session, feed, _gl):
    return certified_load(session, feed, "released")


# ---------------------------------------------------------------- the catalogue


def test_the_catalogue_is_seeded_in_order_with_its_sla_kind(db_session):
    rows = db_session.execute(text("SELECT code, sla_kind, notifies FROM sla_event_types ORDER BY position")).all()
    assert [r.code for r in rows] == list(CATALOGUE)
    assert {r.code: r.sla_kind for r in rows} == {
        "waiting_for_file": "wait_period", "upstream_delayed": "wait_period", "running_long": "minutes",
        "wrong_format": "at_outcome", "empty_file": "at_outcome", "exceptions_over_tolerance": "at_outcome",
        "load_failed": "at_outcome", "success": "none"}
    assert [r.code for r in rows if not r.notifies] == ["success"]


def test_success_cannot_be_configured_by_the_input_or_the_database(db_session):
    with pytest.raises(ValidationError, match="success"):
        SlaTableInput.model_validate({"events": [{"event": "success", "ladder": []}]})
    feed, _ = table_feed(db_session, "syn_ev_success_db", ("load_failed",))
    config = SlaRepository(db_session).current(feed)
    with pytest.raises(DBAPIError, match="not_success"):
        with db_session.begin_nested():
            db_session.execute(text("INSERT INTO sla_config_events (feed_id, sla_config_id, event) VALUES (:f, :c, 'success')"),
                               {"f": feed, "c": config.id})


# ---------------------------------------------------------------- each outcome event from its own signal


@pytest.mark.parametrize(("make", "event"), [
    (breaking, "wrong_format"),
    (failed(EMPTY_FILE_MESSAGE), "empty_file"),
    (held_below_threshold, "exceptions_over_tolerance"),
    (failed("3 values do not cast"), "load_failed"),
    (held_by_rule_error, "load_failed"),
])
def test_each_outcome_opens_its_own_event_and_no_other(db_session, make, event):
    code = f"syn_ev_{event[:12]}_{make.__name__[:6]}"
    feed, gl = table_feed(db_session, code)
    make(db_session, feed, gl)
    before = db_session.scalar(select(func.count()).select_from(ProposalLogEntry))
    done = check(db_session, feed, datetime.now(UTC) + timedelta(minutes=1))
    assert (done.opened, done.sent) == (1, 1) and events_of(db_session, feed) == [event]
    assert told(db_session, f"SLA {event.replace('_', ' ')} level 1: {code}") == 1
    assert db_session.scalar(select(func.count()).select_from(ProposalLogEntry)) == before  # no model call


def test_success_is_never_a_breach_and_never_sends(db_session):
    feed, gl = table_feed(db_session, "syn_ev_success")
    released(db_session, feed, gl)
    done = check(db_session, feed, datetime.now(UTC) + timedelta(minutes=1))
    assert (done.opened, done.sent) == (0, 0) and events_of(db_session, feed) == [] and sends(db_session, feed) == 0


@pytest.mark.parametrize(("make", "configured"), [
    (breaking, ("load_failed", "empty_file")),  # wrong format is the event; not configured: no fallback to load failed
    (failed(EMPTY_FILE_MESSAGE), ("load_failed", "wrong_format")),
    (held_below_threshold, ("load_failed",)),
])
def test_only_the_most_specific_event_opens_and_only_when_configured(db_session, make, configured):
    feed, gl = table_feed(db_session, f"syn_ev_spec_{make.__name__[:8]}", configured)
    make(db_session, feed, gl)
    done = check(db_session, feed, datetime.now(UTC) + timedelta(minutes=1))
    assert (done.opened, done.sent) == (0, 0) and events_of(db_session, feed) == []


def test_running_long_opens_on_its_own_minutes(db_session):
    feed, gl = table_feed(db_session, "syn_ev_long", ("running_long",))
    _repo, load = _received(db_session, feed, gl)
    received = LoadRepository(db_session).get(load.id).received_at
    assert check(db_session, feed, received + timedelta(minutes=29)).opened == 0
    assert check(db_session, feed, received + timedelta(minutes=30)).opened == 1
    assert events_of(db_session, feed) == ["running_long"]


# ---------------------------------------------------------------- a missing delivery: waiting for file or upstream delayed


def test_a_missing_delivery_is_waiting_for_file_with_no_dependency_wait(db_session):
    feed, _ = table_feed(db_session, "syn_ev_wait", live_at=NOW)
    due = next_due()
    assert check(db_session, feed, due + GRACE - timedelta(minutes=1)).opened == 0
    assert check(db_session, feed, due + GRACE).opened == 1
    assert events_of(db_session, feed) == ["waiting_for_file"]
    assert told(db_session, "SLA waiting for file level 1: syn_ev_wait") == 1


def test_a_missing_delivery_while_a_dependency_wait_is_open_is_upstream_delayed(db_session):
    feed, _ = table_feed(db_session, "syn_ev_up_b", live_at=NOW)
    a = feed_a(db_session, "syn_ev_up_a")
    set_dependencies(db_session, feed_id=feed, depends_on=[a], user=TEAM)
    due = next_due()
    DependencyRepository(db_session).add_wait(feed_id=feed, business_date=due.date(), waiting_on=[a], at=due)
    assert check(db_session, feed, due + GRACE).opened == 1
    assert events_of(db_session, feed) == ["upstream_delayed"]
    (detail,) = db_session.scalars(select(SlaBreachRow.detail).where(SlaBreachRow.feed_id == feed))
    assert "It is waiting for syn_ev_up_a" in detail


def test_a_dependency_wait_with_only_waiting_for_file_configured_pages_nobody(db_session):
    feed, _ = table_feed(db_session, "syn_ev_up_off", ("waiting_for_file",), live_at=NOW)
    a = feed_a(db_session, "syn_ev_up_off_a")
    set_dependencies(db_session, feed_id=feed, depends_on=[a], user=TEAM)
    due = next_due()
    DependencyRepository(db_session).add_wait(feed_id=feed, business_date=due.date(), waiting_on=[a], at=due)
    assert check(db_session, feed, due + GRACE).opened == 0 and events_of(db_session, feed) == []


def test_a_due_breach_closes_when_a_load_arrives(db_session):
    feed, _ = table_feed(db_session, "syn_ev_wait_closed", ("waiting_for_file",), live_at=NOW)
    due = next_due()
    check(db_session, feed, due + GRACE)
    certified_load(db_session, feed, "released", received_at=due + GRACE + timedelta(minutes=5))
    assert check(db_session, feed, due + GRACE + timedelta(minutes=10)).closed == 1
