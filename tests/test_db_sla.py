"""Migration 0047 (phase 7.31, T1; plan docs/plans/phase-7.31.md, 2.2, 2.3, 2.14 and 2.16): the SLA tables are append-only, a
config's version is the previous plus 1, and a ladder that does not fit is refused by the database. By raw SQL on the test's
session; each refusal is checked by its message or constraint name."""

from __future__ import annotations

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from core.domain.schedule import ScheduleInput
from core.repositories.feeds import FeedRepository
from core.repositories.schedules import FeedScheduleRepository

CONFIG = ("INSERT INTO sla_configs (feed_id, version, decided_by, running_long_minutes) VALUES (:f, :v, 'dev-backend-team', :rl) "
          "RETURNING id")
LEVEL = ("INSERT INTO sla_levels (feed_id, sla_config_id, event, level, minutes, recipients) "
         "SELECT feed_id, :c, :e, :l, :m, :r FROM sla_configs WHERE id = :c")


@pytest.fixture
def feed(db_session):
    return FeedRepository(db_session).create_candidate(code="syn_sla_guards", name="SLA guards").id


def config(session, feed, *, v=1, rl=None):
    return session.execute(text(CONFIG), {"f": feed, "v": v, "rl": rl}).scalar_one()


def level(session, cfg, *, e="failed", l=1, m=0, r=("dev-exceptions",)):
    session.execute(text(LEVEL), {"c": cfg, "e": e, "l": l, "m": m, "r": list(r)})


def refused(session, match: str, fn):
    with pytest.raises(DBAPIError, match=match):
        with session.begin_nested():
            fn()


def test_a_ladder_that_fits_is_stored(db_session, feed):
    cfg = config(db_session, feed, rl=30)
    level(db_session, cfg, e="failed", l=1, m=0)
    level(db_session, cfg, e="failed", l=2, m=1, r=("dev-operator", "dev-backend-team"))
    level(db_session, cfg, e="running_long", l=1, m=0)
    level(db_session, cfg, e="late", l=1, m=0)
    assert db_session.execute(text("SELECT count(*) FROM sla_levels WHERE sla_config_id = :c"), {"c": cfg}).scalar_one() == 4


def test_a_gap_in_levels_is_refused(db_session, feed):
    cfg = config(db_session, feed)
    refused(db_session, "not the next level", lambda: level(db_session, cfg, l=2, m=5))
    level(db_session, cfg, l=1)
    refused(db_session, "not the next level", lambda: level(db_session, cfg, l=3, m=10))
    refused(db_session, "not the next level", lambda: level(db_session, cfg, l=1))


def test_minutes_must_start_at_0_and_strictly_increase(db_session, feed):
    cfg = config(db_session, feed)
    refused(db_session, "level 1 starts at 0 minutes", lambda: level(db_session, cfg, l=1, m=5))
    level(db_session, cfg, l=1, m=0)
    level(db_session, cfg, l=2, m=10)
    refused(db_session, "more minutes than level 2", lambda: level(db_session, cfg, l=3, m=10))
    refused(db_session, "more minutes than level 2", lambda: level(db_session, cfg, l=3, m=9))


def test_a_level_needs_a_recipient_and_none_blank_and_at_most_4_levels(db_session, feed):
    cfg = config(db_session, feed)
    refused(db_session, "recipients", lambda: level(db_session, cfg, r=()))
    refused(db_session, "recipients", lambda: level(db_session, cfg, r=(" ",)))
    for n, m in ((1, 0), (2, 5), (3, 10), (4, 15)):
        level(db_session, cfg, l=n, m=m)
    refused(db_session, "level", lambda: level(db_session, cfg, l=5, m=20))


def test_an_unknown_event_is_refused_and_drift_is_not_an_event(db_session, feed):
    cfg = config(db_session, feed)
    refused(db_session, "event", lambda: level(db_session, cfg, e="drift"))


def test_running_long_needs_its_minutes_on_the_config(db_session, feed):
    cfg = config(db_session, feed)  # running_long_minutes NULL
    refused(db_session, "running_long_minutes", lambda: level(db_session, cfg, e="running_long"))


def test_late_is_refused_on_a_one_time_feed_and_the_other_events_are_not(db_session, feed):
    FeedScheduleRepository(db_session).add_version(feed_id=feed, schedule=ScheduleInput(kind="one_time"), decided_by="dev-x")
    cfg = config(db_session, feed, rl=30)
    refused(db_session, "one-time", lambda: level(db_session, cfg, e="late"))
    level(db_session, cfg, e="failed")
    level(db_session, cfg, e="running_long")


def test_the_version_is_the_previous_plus_1_and_levels_go_on_the_latest_only(db_session, feed):
    refused(db_session, "version", lambda: config(db_session, feed, v=2))
    first = config(db_session, feed, v=1)
    refused(db_session, "version", lambda: config(db_session, feed, v=3))
    config(db_session, feed, v=2)
    refused(db_session, "latest", lambda: level(db_session, first))


@pytest.mark.parametrize("table", ["sla_configs", "sla_levels"])
def test_the_config_tables_cannot_be_updated_deleted_or_truncated(db_session, feed, table):
    level(db_session, config(db_session, feed))
    for sql in (f"UPDATE {table} SET created_at = created_at", f"DELETE FROM {table}", f"TRUNCATE {table}"):
        # a TRUNCATE of sla_configs is refused by sla_levels' foreign key before the trigger is reached
        refused(db_session, "refused|referenced in a foreign key", lambda sql=sql: db_session.execute(text(sql)))


def breach(session, feed, cfg, *, event="failed", load=None, due=None):
    return session.execute(text(
        "INSERT INTO sla_breaches (feed_id, event, due_at, load_id, sla_config_id, breached_at, opened_at, detail) "
        "VALUES (:f, :e, :d, :l, :c, now(), now(), 'x') RETURNING id"),
        {"f": feed, "e": event, "d": due, "l": load, "c": cfg}).scalar_one()


def send(session, b, n):
    session.execute(text("INSERT INTO escalation_sends (feed_id, breach_id, level, recipients, sent_at) "
                         "SELECT feed_id, :b, :n, :r, now() FROM sla_breaches WHERE id = :b"),
                    {"b": b, "n": n, "r": ["dev-exceptions"]})


def test_a_breach_names_a_due_for_late_and_a_load_for_the_others_once_each(db_session, feed):
    from tests.configured import certified_load
    from tests.onboarded import registered_feed

    registered_feed(db_session, feed)
    load = certified_load(db_session, feed, "held", rows=10).id
    cfg = config(db_session, feed)
    refused(db_session, "due_or_load", lambda: breach(db_session, feed, cfg, event="late", load=load))
    refused(db_session, "due_or_load", lambda: breach(db_session, feed, cfg, event="failed"))
    breach(db_session, feed, cfg, load=load)
    refused(db_session, "uq_sla_breaches_load", lambda: breach(db_session, feed, cfg, load=load))
    breach(db_session, feed, cfg, event="late", due="2026-12-01T07:00Z")
    refused(db_session, "uq_sla_breaches_due", lambda: breach(db_session, feed, cfg, event="late", due="2026-12-01T07:00Z"))


def test_a_level_is_sent_once_in_order_and_never_after_the_breach_closed(db_session, feed):
    cfg = config(db_session, feed)
    b = breach(db_session, feed, cfg, event="late", due="2026-12-01T07:00Z")
    refused(db_session, "level 1 first", lambda: send(db_session, b, 2))
    send(db_session, b, 1)
    refused(db_session, "uq_escalation_sends", lambda: send(db_session, b, 1))
    db_session.execute(text("INSERT INTO breach_closures (feed_id, breach_id, closed_at, reason) "
                            "SELECT feed_id, :b, now(), 'x' FROM sla_breaches WHERE id = :b"), {"b": b})
    refused(db_session, "closed", lambda: send(db_session, b, 2))
    for table in ("sla_breaches", "escalation_sends", "breach_closures"):
        refused(db_session, "refused", lambda table=table: db_session.execute(text(f"DELETE FROM {table}")))
