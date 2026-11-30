"""Phase 7.23, T4: a change with impact is recorded once and each affected consumer is told once (core/steps/impact_notices.py).
No model call: the notice text is built from the impact by code."""

from __future__ import annotations

import pytest
from sqlalchemy import func, select, text

from core.domain.impact import IMPACT_KINDS
from core.repositories.impact_records import ImpactRecordRepository
from core.repositories.tables import ImpactRecordRow, ProposalLogEntry
from core.steps import impact_of as impact_module
from core.steps.impact_notices import settle_impact
from core.steps.impact_of import ImpactRequest, impact_of
from ports.notify.inapp import InAppNotifier
from tests.impact_world import GRANTEE, OWNER, RILEY, world  # noqa: F401

TYPE_CHANGE = {"kind": "column_type_changed", "column": "traded_qty", "was": "BIGINT", "now": "VARCHAR"}


def judge(world, change: dict, feed=None):
    return impact_of(world.session, ImpactRequest.model_validate({"feed_id": (feed or world.feed).id, "changes": [change]}))


def settle(world, change: dict, *, source: str = "p1", by: str = "dev-backend-team", feed=None):
    return settle_impact(world.session, judge(world, change, feed), source=source, approved_by=by,
                         notifier=InAppNotifier(world.session))


def notices(world, recipient: str):
    return [r for r in world.session.execute(text(
        "SELECT subject, body, link FROM notifications WHERE recipient = :r AND subject NOT LIKE 'Ready%' "
        "AND subject NOT LIKE 'Load held%' ORDER BY created_at"), {"r": recipient})]  # what the world itself told them is left out


def records(world):
    return list(world.session.scalars(select(ImpactRecordRow).order_by(ImpactRecordRow.created_at)))


def test_the_kinds_the_table_allows_are_the_kinds_impact_of_accepts():
    union = impact_module.Change.__args__[0]  # Annotated[Union[...], Field(discriminator)]
    kinds = {m.model_fields["kind"].default for m in union.__args__}
    assert kinds == set(IMPACT_KINDS)


def test_a_breaking_change_is_recorded_and_each_consumer_is_told_once_naming_the_product_and_the_column(world):
    [done] = settle(world, TYPE_CHANGE)
    assert done.recorded and set(done.told) == {RILEY, GRANTEE}
    for person in (RILEY, GRANTEE):
        [(subject, body, link)] = notices(world, person)
        assert subject == "traded_qty in Syn loadable changed type"
        assert "BIGINT to VARCHAR" in body and "Syn loadable" in body
        assert link == "#/product/syn_loadable"
    [record] = records(world)
    assert (record.kind, record.severity, record.approved_by, record.feed_code, record.product_code) == (
        "column_type_changed", "breaking", "dev-backend-team", "syn_loadable", "syn_loadable")
    assert record.change_key == f"column_type_changed:p1:{world.feed.id}"
    assert set(record.detail["told"]) == {RILEY, GRANTEE} and record.detail["item"]["columns"][0]["element_key"] == "volume"


def test_the_same_change_again_writes_no_second_record_and_no_second_notice(world):
    settle(world, TYPE_CHANGE)
    [again] = settle(world, TYPE_CHANGE)
    assert not again.recorded and again.told == []
    assert len(records(world)) == 1 and len(notices(world, RILEY)) == 1


def test_another_change_of_the_same_kind_is_a_new_change_and_tells_again(world):
    settle(world, TYPE_CHANGE, source="p1")
    settle(world, TYPE_CHANGE, source="p2")
    assert len(records(world)) == 2 and len(notices(world, RILEY)) == 2


def test_the_same_change_source_on_another_feed_is_another_record(world):
    settle(world, TYPE_CHANGE, source="p1")
    [other] = settle(world, TYPE_CHANGE, source="p1", feed=world.second)
    assert other.recorded and other.told == []  # nobody asked for the second feed's product
    assert len(records(world)) == 2


def test_a_person_who_asked_and_was_granted_is_told_once(world):
    from core.repositories.grants import ProductGrantRepository

    ProductGrantRepository(world.session).record(product_id=world.product.id, subject_type="user", subject=RILEY,
                                                  action="grant", decided_by=OWNER)
    settle(world, TYPE_CHANGE)
    assert len(notices(world, RILEY)) == 1


def test_an_informational_change_is_recorded_but_nobody_is_told(world):
    [done] = settle(world, {"kind": "column_added", "column": "BEST_FCF"})
    assert done.recorded and done.told == []
    assert records(world)[0].severity == "informational" and notices(world, RILEY) == []


def test_a_change_with_no_impact_writes_nothing(world):
    assert settle(world, {"kind": "new_code_version"}) == []
    assert records(world) == []


def test_a_deleted_feed_is_recorded_but_its_own_notice_stays_the_only_one(world):
    [done] = settle(world, {"kind": "feed_deleted"})
    assert done.recorded and done.told == [] and notices(world, RILEY) == []


@pytest.mark.parametrize("change, subject", [
    ({"kind": "column_removed", "column": "traded_qty"}, "traded_qty in Syn loadable is missing from the delivery"),
    ({"kind": "column_ignored", "column": "traded_qty"}, "traded_qty in Syn loadable is being left out"),
    ({"kind": "mapping_changed", "column": "traded_qty", "element_key": "close_price"}, "traded_qty in Syn loadable will become another column"),
    ({"kind": "feed_paused"}, "Syn loadable is paused"),
    ({"kind": "load_held"}, "Syn loadable was not refreshed today"),
    ({"kind": "delivery_missing"}, "Syn loadable was not refreshed today"),
    ({"kind": "schedule_changed", "schedule": {"kind": "one_time"}}, "Syn loadable will no longer be refreshed"),
])
def test_each_kind_of_change_has_its_own_words(world, change, subject):
    settle(world, change)
    assert notices(world, RILEY)[0][0] == subject


def test_a_new_code_version_that_drops_a_column_names_it(world):
    from tests.configured import approved_mapping

    approved_mapping(world.session, world.feed.id, "traded_qty", "close_price")
    settle(world, {"kind": "new_code_version"})
    assert notices(world, RILEY)[0][0] == "traded_qty in Syn loadable leaves the product"


def test_an_element_change_tells_the_consumers_of_every_product_that_holds_it(world):
    from tests.test_impact_of import upload_row

    proposal_id = upload_row(world, "volume", data_type="decimal")
    result = impact_of(world.session, ImpactRequest.model_validate(
        {"changes": [{"kind": "glossary_import", "proposal_id": proposal_id}]}))
    done = settle_impact(world.session, result, source=str(proposal_id), approved_by="dev-glossary-owner",
                         notifier=InAppNotifier(world.session))
    assert {d.item.product_code for d in done} == {"syn_loadable", "syn_second"}
    assert notices(world, RILEY)[0][0] == "traded_qty in Syn loadable: its data type changed in the glossary"
    assert {r.feed_code for r in records(world)} == {"syn_loadable", "syn_second"}


def test_recording_and_telling_call_no_model(world):
    logged = select(func.count()).select_from(ProposalLogEntry)
    before = world.session.scalar(logged)
    settle(world, TYPE_CHANGE)
    assert world.session.scalar(logged) == before


def test_the_feeds_recent_changes_list_newest_first(world):
    settle(world, TYPE_CHANGE, source="p1")
    settle(world, {"kind": "feed_paused"}, source="e1")
    listed = ImpactRecordRepository(world.session).list_for_feed(world.feed.id)
    assert [r.kind for r in listed] == ["feed_paused", "column_type_changed"]
