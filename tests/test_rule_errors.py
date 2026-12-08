"""Phase 7.33b, T1: a broken rule holds a scheduled load instead of failing it (docs/plans/phase-7.33b.md). No model call.

A rule that errors or times out in a scheduled load is a row of the append-only rule_errors (migration 0048); the other rules
run, the records keep their flags, and step 15 holds the load whatever its score. The certification check allows held above
the threshold only with a rule error. A go-live test load still fails on one.
"""

from __future__ import annotations

from decimal import Decimal
from types import SimpleNamespace

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from core.repositories.certifications import LoadCertificationRepository
from core.repositories.feeds import FeedRepository
from core.repositories.standard_records import StandardRecordRepository
from core.steps.s15_certify import HeldConsumersWarned, Released
from core.steps.s20_create_product import FinishContext
from ports.notify.inapp import InAppNotifier
from ports.storage.local import LocalBlobStore
from tests.configured import approved_mapping, approved_rule, go_live, volume_csv
from tests.step_chains import run_scheduled

VOLUME = ("volume_over_100000", "SELECT _row FROM curated WHERE volume > 100000")
ENDS_IN_1 = ("id_ends_in_1", "SELECT _row FROM curated WHERE instrument_id LIKE '%1'")
BROKEN = ("broken", "SELECT _row FROM curated WHERE no_such_column = 1")
SLOW = ("slow", "SELECT _row FROM curated WHERE (SELECT sum(range) FROM range(50000000000)) < 0")


def live_feed_with(session, rules, code: str = "syn_rule_errors"):
    """A registered feed of volume_csv() with these rules and a go-live pinning them."""
    from tests.onboarded import registered_feed

    feed = FeedRepository(session).create_candidate(code=code, name="Rule errors", source_code=code,
                                                    connector="local_file", source_ref=f"files/{code}.csv")
    registered_feed(session, feed.id, owner_id="dev-data-owner", visibility="open")
    for field, key in (("instr_id", "instrument_id"), ("trade_date", "price_date"), ("traded_qty", "volume")):
        approved_mapping(session, feed.id, field, key)
    for key, sql in rules:
        approved_rule(session, feed.id, key, sql=sql, description=f"Synthetic {key}.")
    return feed.id, go_live(session, feed.id)


@pytest.fixture
def world(db_session, glossary, tmp_path):
    context = FinishContext(notifier=InAppNotifier(db_session), threshold=Decimal("90"), operations=["dev-operations"],
                            backend_team=["dev-backend-team"])
    return SimpleNamespace(session=db_session, blobs=LocalBlobStore(tmp_path / "blob"), context=context, n=0)


def deliver(world, feed, live, content: str, **kw):
    world.n += 1
    key = f"raw/syn_rule_errors/{world.n}/f.csv"
    world.blobs.put(key, content.encode())
    return run_scheduled(world.session, world.blobs, feed, live.id, file_ref=key, context=world.context, **kw)


def rule_errors(session, load_id):
    return session.execute(text("SELECT rule_key, error FROM rule_errors WHERE load_id = :l ORDER BY rule_key"),
                           {"l": load_id}).all()


def test_one_broken_rule_is_logged_the_others_flag_and_the_load_is_held_with_its_records(world):
    feed, live = live_feed_with(world.session, [VOLUME, BROKEN, ENDS_IN_1])
    finished = deliver(world, feed, live, volume_csv(20, 1))  # rows 1 (volume, ends in 1) and 11 (ends in 1): 90.0

    assert finished.run.load.status == "held"
    certification = finished.certification
    assert isinstance(certification, HeldConsumersWarned)
    assert (certification.trust_score, certification.reason, certification.rule_errors) == (
        Decimal("90.0"), "rule_error", ["broken"])  # at the threshold, still held: a rule did not run
    (error,) = rule_errors(world.session, finished.run.load.id)
    assert error.rule_key == "broken" and "no_such_column" in error.error
    flags = {r.row_number: r.flags for r in StandardRecordRepository(world.session).list_for_load(finished.run.load.id)}
    assert len(flags) == 20 and flags[1] == ["id_ends_in_1", "volume_over_100000"] and flags[11] == ["id_ends_in_1"]
    validated = finished.run.stages[2]
    assert validated.detail["rules"] == {"volume_over_100000": 1, "id_ends_in_1": 2}
    assert [e["rule_key"] for e in validated.detail["rule_errors"]] == ["broken"]
    stored = LoadCertificationRepository(world.session).for_load(finished.run.load.id)
    assert stored.outcome == "held_consumers_warned" and "dev-data-owner" in stored.warned
    body = world.session.execute(text("SELECT body FROM notifications WHERE subject LIKE 'Load held%' LIMIT 1")).scalar()
    assert "broken" in body and "the data released earlier stays available" in body


def test_a_rule_past_the_time_limit_is_logged_the_same_way(world):
    feed, live = live_feed_with(world.session, [VOLUME, SLOW])
    finished = deliver(world, feed, live, volume_csv(10, 0), rule_timeout_seconds=1)
    assert finished.run.load.status == "held"
    (error,) = rule_errors(world.session, finished.run.load.id)
    assert error.rule_key == "slow" and "stopped after" in error.error
    assert finished.run.stages[2].detail["rules"] == {"volume_over_100000": 0}


def test_a_load_with_no_rule_error_above_the_threshold_is_released_as_before(world):
    feed, live = live_feed_with(world.session, [VOLUME, ENDS_IN_1])
    finished = deliver(world, feed, live, volume_csv(20, 1))  # 90.0
    assert isinstance(finished.certification, Released) and finished.run.load.status == "released"
    assert rule_errors(world.session, finished.run.load.id) == []


def test_a_rule_error_with_a_perfect_score_is_still_held(world):
    feed, live = live_feed_with(world.session, [BROKEN])
    finished = deliver(world, feed, live, volume_csv(4, 0))  # no rule ran that flags: 100.0
    assert finished.certification.trust_score == Decimal("100.0") and finished.run.load.status == "held"


def test_the_database_refuses_held_above_the_threshold_without_a_rule_error(world, monkeypatch):
    real = LoadCertificationRepository.add

    def always_held(self, **fields):
        return real(self, **{**fields, "outcome": "held_consumers_warned"})

    feed, live = live_feed_with(world.session, [VOLUME])
    monkeypatch.setattr(LoadCertificationRepository, "add", always_held)
    finished = deliver(world, feed, live, volume_csv(4, 0))  # 100.0, no rule error
    assert finished.run.load.status == "failed_rolled_back" and "certify" in finished.run.load.failure
    assert "does not fit" in finished.run.load.failure


def test_the_database_refuses_released_with_a_rule_error(world, monkeypatch):
    real = LoadCertificationRepository.add

    def always_released(self, **fields):
        return real(self, **{**fields, "outcome": "released"})

    feed, live = live_feed_with(world.session, [BROKEN])
    monkeypatch.setattr(LoadCertificationRepository, "add", always_released)
    finished = deliver(world, feed, live, volume_csv(4, 0))
    assert finished.run.load.status == "failed_rolled_back" and "does not fit" in finished.run.load.failure
    assert rule_errors(world.session, finished.run.load.id) == []  # rolled back with the records


def test_rule_errors_are_append_only_and_only_for_a_received_scheduled_load(world):
    feed, live = live_feed_with(world.session, [BROKEN])
    load_id = deliver(world, feed, live, volume_csv(4, 0)).run.load.id
    s = world.session
    for statement in ("UPDATE rule_errors SET error = 'x'", "DELETE FROM rule_errors"):
        with pytest.raises(DBAPIError), s.begin_nested():
            s.execute(text(statement))
    with pytest.raises(DBAPIError, match="received scheduled load"), s.begin_nested():  # the load is held now
        s.execute(text("INSERT INTO rule_errors (feed_id, load_id, rule_key, error, at) "
                       "VALUES (:f, :l, 'other', 'x', now())"), {"f": feed, "l": load_id})


def test_deleting_the_feed_deletes_its_rule_errors(world):
    feed, live = live_feed_with(world.session, [BROKEN])
    deliver(world, feed, live, volume_csv(4, 0))
    world.session.execute(text("SELECT amaze_delete_feed(:f, 'dev-operator', 'Synthetic: the demo is over.')"),
                          {"f": feed})
    assert world.session.execute(text("SELECT count(*) FROM rule_errors WHERE feed_id = :f"), {"f": feed}).scalar() == 0


# ---------------------------------------------------------------- T2 people see it and can act


def held_by_a_broken_rule(world):
    feed, live = live_feed_with(world.session, [VOLUME, BROKEN])
    finished = deliver(world, feed, live, volume_csv(4, 0))
    assert finished.run.load.status == "held"
    return feed, finished.run.load


def test_the_exception_manager_lists_a_rule_error_group_with_its_error_open(world):
    from core.steps.exception_manager import list_exceptions

    feed, load = held_by_a_broken_rule(world)
    found = list_exceptions(world.session, feed=str(feed))
    assert found.outcome == "exceptions_found"
    (group,) = [g for g in found.groups if g.load_id == load.id]
    assert (group.kind, group.rule_key, group.group_key, group.status) == ("rule_error", "broken", "rule_error:broken", "open")
    assert group.description.startswith("Rule error: broken.") and "no_such_column" in group.description
    assert group.rows_flagged == 0 and group.samples == [] and group.next_role == "exception_manager"


def test_monitoring_says_held_rule_error_in_red(world):
    from core.steps.monitoring import monitoring_for

    feed, _ = held_by_a_broken_rule(world)
    shown = monitoring_for(world.session)
    (row,) = [r for r in shown.rows if r.feed_id == feed]
    assert row.severity == "red" and row.reasons[0] == "Held: rule error"
    assert any(a.text.endswith("rule error: broken") for a in shown.alerts if a.feed_id == feed)


def test_the_feed_page_lists_the_loads_rule_errors(world):
    from core.steps.feed_page import load_on_page

    _feed, load = held_by_a_broken_rule(world)
    shown = load_on_page(world.session, load)  # what the feed page's Loads section shows of each load
    assert [(e.rule_key, "no_such_column" in e.error) for e in shown.rule_errors] == [("broken", True)]


def test_the_sla_failed_event_opens_for_the_held_load(world):
    from datetime import UTC, datetime, timedelta

    from core.domain.sla import SlaInput
    from core.repositories.sla import SlaRepository
    from core.steps.sla_check import check_feed

    feed, load = held_by_a_broken_rule(world)
    SlaRepository(world.session).add_version(feed_id=feed, decided_by="dev-backend-team", sla=SlaInput.model_validate(
        {"failed": [{"level": 1, "minutes": 0, "recipients": ["dev-exceptions"]}]}))
    checked = check_feed(world.session, feed_id=feed, now=datetime.now(UTC) + timedelta(minutes=1),
                         notifier=InAppNotifier(world.session))
    assert checked.opened == 1
    # phase 7.39: a load held by a rule error is load_failed (7.31's failed, converted), not exceptions over tolerance
    assert world.session.execute(text("SELECT event, load_id FROM sla_breaches WHERE feed_id = :f"), {"f": feed}).one() == (
        "load_failed", load.id)


def test_after_the_rule_is_fixed_and_live_again_the_existing_rerun_releases(world):
    from core.domain.profiling import FileColumn
    from core.steps.exceptions import start_rerun
    from tests.conftest import dev_user_for
    from tests.onboarded import profiled
    from tests.step_chains import run_received

    feed, held = held_by_a_broken_rule(world)
    profiled(world.session, feed, columns=[  # step 12 compares the rerun with the latest profile: the volume file's
        FileColumn(name=n, type=t, null_count=0, null_rate=0.0, distinct_count=1)
        for n, t in (("instr_id", "VARCHAR"), ("trade_date", "DATE"), ("traded_qty", "BIGINT"))])
    manager = dev_user_for("exception_manager")
    assert start_rerun(world.session, load_id=held.id, reason="Nothing fixed yet.", user=manager).outcome == (
        "nothing_to_rerun")
    approved_rule(world.session, feed, "broken", sql="SELECT _row FROM curated WHERE volume < 0",
                  description="Fixed: volume is not negative.")  # the rule's next version
    go_live(world.session, feed)  # and the owner's go-live of it
    started = start_rerun(world.session, load_id=held.id, reason="The broken rule is fixed and live.", user=manager)
    assert started.outcome == "rerun_started"
    _arrival, finished = run_received(world.session, world.blobs, started.load_id, context=world.context)
    assert finished.run.load.status == "released" and rule_errors(world.session, started.load_id) == []
    from core.steps.exception_manager import list_exceptions

    closed = list_exceptions(world.session, feed=str(feed), status="rerun_released")
    assert [g.group_key for g in closed.groups if g.load_id == held.id] == ["rule_error:broken"]
