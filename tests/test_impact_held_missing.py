"""Phase 7.23, T4: a held load and a missing delivery tell each consumer once, naming the product (no model call)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from sqlalchemy import select, text

from core.repositories.tables import ImpactRecordRow
from core.steps.deliveries import record_missing_alerts
from ports.notify.inapp import InAppNotifier
from tests.configured import volume_csv
from tests.impact_world import GRANTEE, OWNER, RILEY, deliver, world  # noqa: F401

OPERATIONS = "dev-operations"
TEAM = "dev-backend-team"


def subjects(world, recipient: str, like: str = "%") -> list[str]:
    return [s for (s,) in world.session.execute(text(
        "SELECT subject FROM notifications WHERE recipient = :r AND subject LIKE :l AND subject NOT LIKE 'Ready%' "
        "ORDER BY created_at"), {"r": recipient, "l": like})]


def records(world, kind):
    return list(world.session.scalars(select(ImpactRecordRow).where(ImpactRecordRow.kind == kind)))


def test_a_held_load_tells_each_consumer_the_product_was_not_refreshed_and_the_team_the_old_way(world):
    finished = deliver(world, world.feed, volume_csv(10, 5))  # 50.0: held
    assert finished.run.load.status == "held"
    for consumer in (RILEY, GRANTEE):
        assert subjects(world, consumer) == ["Syn loadable was not refreshed today"]  # one notice, not two
    for staff in (OWNER, OPERATIONS, TEAM):
        assert subjects(world, staff) == ["Load held: syn_loadable"]
    [record] = records(world, "load_held")
    assert (record.approved_by, record.severity, record.change_key) == (
        "system", "changed", f"load_held:{finished.run.load.id}:{world.feed.id}")
    assert {RILEY, GRANTEE} <= set(finished.certification.warned)  # the certification names everyone told


def test_a_released_load_tells_the_consumers_nothing_new(world):
    deliver(world, world.feed, volume_csv(10, 0))
    assert subjects(world, RILEY) == [] and records(world, "load_held") == []


def test_every_held_load_is_its_own_change(world):
    deliver(world, world.feed, volume_csv(10, 5))
    deliver(world, world.feed, volume_csv(10, 6))
    assert len(subjects(world, RILEY)) == 2 and len(records(world, "load_held")) == 2


def test_a_missing_delivery_tells_the_owner_as_before_and_each_consumer_once(world):
    now = datetime.now(UTC) + timedelta(days=3)
    first = record_missing_alerts(world.session, feed_id=world.feed.id, notifier=InAppNotifier(world.session), now=now)
    assert len(first) >= 2  # the days since the go-live that nothing came
    assert subjects(world, OWNER, "Delivery missing%") == ["Delivery missing: syn_loadable"] * len(first)
    for consumer in (RILEY, GRANTEE):
        assert subjects(world, consumer) == ["Syn loadable was not refreshed today"] * len(first)
    assert len(records(world, "delivery_missing")) == len(first)
    again = record_missing_alerts(world.session, feed_id=world.feed.id, notifier=InAppNotifier(world.session), now=now)
    assert again == [] and len(subjects(world, RILEY)) == len(first)  # once for each expected delivery


def test_a_feed_nobody_consumes_still_records_its_missing_delivery(world):
    now = datetime.now(UTC) + timedelta(days=3)
    sent = record_missing_alerts(world.session, feed_id=world.second.id, notifier=InAppNotifier(world.session), now=now)
    assert sent and subjects(world, RILEY) == []
    assert {r.feed_code for r in records(world, "delivery_missing")} == {"syn_second"}
