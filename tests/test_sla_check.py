"""Phase 7.31, T2 (plan docs/plans/phase-7.31.md, assumptions 7 to 17): the SLA check. With `now` injected it opens breaches,
sends each level once (the row before anyone is told), and closes a breach when its cause is over. No model call, no fetch,
no load.

The schedule is the tests' default (daily 06:30 UTC, 120 minutes wait period). No wall clock (7.36e): a test that judges a
late delivery gives the go-live its time, NOW, and `due` is the first 06:30 after it. SLA_TEST_NOW moves NOW's time of day.
The other tests judge only against a load's own stored time.

Phase 7.39: a 7.31 ladder is converted to events (late -> waiting_for_file and upstream_delayed; failed -> load_failed and the
three other outcome events), so a late delivery is "waiting for file" and a load held below the threshold is "exceptions over
tolerance" in the subjects."""

from __future__ import annotations

import os
import threading
from contextlib import contextmanager
from datetime import UTC, date, datetime, time, timedelta

import pytest
from sqlalchemy import event, func, select
from sqlalchemy.orm import Session

from core.domain.sla import SlaInput
from core.repositories.feeds import FeedRepository
from core.repositories.loads import LoadRepository
from core.repositories.sla import SlaRepository
from core.repositories.tables import EscalationSendRow, FeedGoLiveRow, ProposalLogEntry, SlaBreachRow
from core.steps.deliveries import record_missing_alerts
from core.steps.sla import breaches
from core.steps.sla_check import check_feed, check_slas
from ports.notify.inapp import InAppNotifier, NotificationRow
from tests.configured import certified_load, go_live
from tests.conftest import fresh_schema, replay_ddl
from tests.onboarded import registered_feed

GRACE = timedelta(minutes=120)
LEVEL2 = 30
LADDER = [{"level": 1, "minutes": 0, "recipients": ["dev-exceptions"]},
          {"level": 2, "minutes": LEVEL2, "recipients": ["dev-operator"]}]


NOW = datetime.combine(date(2026, 11, 2), time.fromisoformat(os.environ.get("SLA_TEST_NOW", "06:25")), tzinfo=UTC)


def next_due() -> datetime:
    due = datetime.combine(NOW.date(), time(6, 30), tzinfo=UTC)
    return due if due > NOW else due + timedelta(days=1)


@contextmanager
def gone_live_at(at: datetime | None):
    """Go-live rows made inside carry `at` instead of the database's clock; None changes nothing."""
    def stamp(_mapper, _connection, row):
        row.created_at = at

    if at is None:
        yield
        return
    event.listen(FeedGoLiveRow, "before_insert", stamp)
    try:
        yield
    finally:
        event.remove(FeedGoLiveRow, "before_insert", stamp)


def live_feed(session, code: str, *, live_at: datetime | None = None, **sla) -> tuple:
    feed = FeedRepository(session).create_candidate(code=code, name=code)
    registered_feed(session, feed.id)  # the default schedule, version 1
    with gone_live_at(live_at):
        gl = go_live(session, feed.id)
    if sla:
        SlaRepository(session).add_version(feed_id=feed.id, sla=SlaInput.model_validate(sla), decided_by="dev-backend-team")
    return feed.id, gl


def check(session, feed, now, **kw):
    return check_feed(session, feed_id=feed, now=now, notifier=InAppNotifier(session), **kw)


def told(session, recipient: str, subject_start: str) -> int:
    return session.scalar(select(func.count()).select_from(NotificationRow).where(
        NotificationRow.recipient == recipient, NotificationRow.subject.startswith(subject_start)))


def sent_levels(session, feed) -> list[int]:
    return sorted(session.scalars(select(EscalationSendRow.level).where(EscalationSendRow.feed_id == feed)))


def test_late_opens_at_due_plus_wait_and_escalates_once_per_level(db_session):
    feed, _ = live_feed(db_session, "syn_sla_late", live_at=NOW, late=LADDER)
    due = next_due()
    before = db_session.scalar(select(func.count()).select_from(ProposalLogEntry))
    assert check(db_session, feed, due + GRACE - timedelta(minutes=1)).opened == 0
    assert db_session.scalar(select(func.count()).select_from(SlaBreachRow).where(SlaBreachRow.feed_id == feed)) == 0
    first = check(db_session, feed, due + GRACE)
    assert (first.opened, first.sent) == (1, 1) and sent_levels(db_session, feed) == [1]
    assert told(db_session, "dev-exceptions", "SLA waiting for file level 1: syn_sla_late") == 1
    assert check(db_session, feed, due + GRACE + timedelta(minutes=LEVEL2 - 1)).sent == 0
    at_level_2 = due + GRACE + timedelta(minutes=LEVEL2)
    assert check(db_session, feed, at_level_2).sent == 1 and sent_levels(db_session, feed) == [1, 2]
    assert check(db_session, feed, at_level_2).sent == 0  # a second check sends nothing again
    assert told(db_session, "dev-operator", "SLA waiting for file level 2: syn_sla_late") == 1
    assert told(db_session, "dev-exceptions", "SLA waiting for file level") == 1
    (breach,) = breaches(db_session, [feed])
    assert breach.event == "waiting_for_file" and breach.due_at == due and breach.breached_at == due + GRACE
    assert db_session.scalar(select(func.count()).select_from(ProposalLogEntry)) == before  # no model call


def test_a_load_received_after_level_1_closes_the_breach_and_stops_level_2(db_session):
    feed, _ = live_feed(db_session, "syn_sla_late_closed", live_at=NOW, late=LADDER)
    due = next_due()
    check(db_session, feed, due + GRACE)
    certified_load(db_session, feed, "released", received_at=due + GRACE + timedelta(minutes=5))
    result = check(db_session, feed, due + GRACE + timedelta(minutes=LEVEL2))
    assert (result.closed, result.sent) == (1, 0) and sent_levels(db_session, feed) == [1]
    (breach,) = breaches(db_session, [feed])
    assert breach.closed_at == due + GRACE + timedelta(minutes=LEVEL2) and breach.closed_reason


def test_a_drop_folder_file_that_arrived_opens_no_late_breach(db_session):
    feed, _ = live_feed(db_session, "syn_sla_arrived", live_at=NOW, late=LADDER)
    result = check(db_session, feed, next_due() + GRACE, arrived=True)
    assert result.opened == 0 and result.arrived_not_loaded is True


def test_failed_opens_at_a_held_load_and_closes_when_a_later_load_is_released(db_session):
    feed, _ = live_feed(db_session, "syn_sla_failed", failed=[{"level": 1, "minutes": 0, "recipients": ["dev-exceptions"]},
                                                               {"level": 2, "minutes": 1, "recipients": ["dev-operator"]}])
    held = certified_load(db_session, feed, "held")
    moment = LoadRepository(db_session).get(held.id).finished_at
    first = check(db_session, feed, moment + timedelta(seconds=1))
    assert (first.opened, first.sent) == (1, 1)
    assert told(db_session, "dev-exceptions", "SLA exceptions over tolerance level 1: syn_sla_failed") == 1
    assert check(db_session, feed, moment + timedelta(minutes=1)).sent == 1
    assert told(db_session, "dev-operator", "SLA exceptions over tolerance level 2: syn_sla_failed") == 1
    certified_load(db_session, feed, "released")
    assert check(db_session, feed, moment + timedelta(minutes=2)).closed == 1
    (breach,) = breaches(db_session, [feed])
    assert breach.load_id == held.id and breach.closed_at is not None


def test_running_long_opens_on_a_load_left_received(db_session):
    feed, gl = live_feed(db_session, "syn_sla_long", running_long=[{"level": 1, "minutes": 0, "recipients": ["dev-exceptions"]}],
                         running_long_minutes=30)
    load = LoadRepository(db_session).create(feed_id=feed, file_ref=f"local://raw/{feed}/x.csv", purpose="scheduled",
                                             go_live_id=gl.id)
    received = LoadRepository(db_session).get(load.id).received_at
    assert check(db_session, feed, received + timedelta(minutes=29)).opened == 0
    result = check(db_session, feed, received + timedelta(minutes=30))
    assert (result.opened, result.sent) == (1, 1)
    assert told(db_session, "dev-exceptions", "SLA running long level 1: syn_sla_long") == 1


def test_a_breach_older_than_a_day_is_not_opened(db_session):
    feed, _ = live_feed(db_session, "syn_sla_old", failed=[{"level": 1, "minutes": 0, "recipients": ["dev-exceptions"]}])
    held = certified_load(db_session, feed, "held")
    moment = LoadRepository(db_session).get(held.id).finished_at
    assert check(db_session, feed, moment + timedelta(hours=25)).opened == 0


def test_a_feed_without_an_sla_late_event_keeps_the_daily_missing_alert(db_session):
    plain, _ = live_feed(db_session, "syn_sla_none", live_at=NOW)
    with_sla, _ = live_feed(db_session, "syn_sla_with_late", live_at=NOW, late=LADDER)
    after = next_due() + GRACE + timedelta(minutes=1)
    notifier = InAppNotifier(db_session)
    assert len(record_missing_alerts(db_session, feed_id=plain, notifier=notifier, now=after)) == 1
    assert record_missing_alerts(db_session, feed_id=with_sla, notifier=notifier, now=after) == []


@pytest.fixture
def committed(test_database_url, offline_ddl):
    with fresh_schema(test_database_url, "sla_race") as (engine, _url, _schema):
        replay_ddl(engine, offline_ddl)
        with Session(engine) as session:
            feed, _ = live_feed(session, "syn_sla_race", live_at=NOW, late=LADDER)
            session.commit()
        yield engine, feed


def test_two_checks_at_once_send_each_level_once(committed):
    engine, feed = committed
    at_level_2 = next_due() + GRACE + timedelta(minutes=LEVEL2)
    barrier, errors = threading.Barrier(2), []

    def one():
        try:
            barrier.wait(5)
            check_slas(lambda: Session(engine), now=at_level_2, notifier_for=InAppNotifier, dropzone_root=None)
        except Exception as exc:  # pragma: no cover - reported below
            errors.append(exc)

    threads = [threading.Thread(target=one) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(30)
    assert errors == []
    with Session(engine) as session:
        assert sent_levels(session, feed) == [1, 2]
        assert told(session, "dev-exceptions", "SLA waiting for file level 1") == 1
        assert told(session, "dev-operator", "SLA waiting for file level 2") == 1
