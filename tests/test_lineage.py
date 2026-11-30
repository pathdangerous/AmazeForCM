"""Phase 7.23, T5: the lineage of a feed (file, feed, mapped elements, product columns, consumers), its recent changes, and how
many feeds and product columns each glossary element is used by (core/steps/lineage.py). Read only, no model call."""

from __future__ import annotations

from uuid import uuid4

import pytest
from sqlalchemy import func, select

from core.repositories.tables import ProposalLogEntry
from core.steps.impact_notices import judge, settle_impact
from core.steps.impact_of import ColumnTypeChanged, FeedPaused
from core.steps.lineage import feed_lineage, glossary_usage
from ports.notify.inapp import InAppNotifier
from tests.impact_world import GRANTEE, RILEY, world  # noqa: F401


def lineage(world, feed=None):
    result = feed_lineage(world.session, (feed or world.feed).id, names=lambda u: {RILEY: "Riley Requester"}.get(u, u))
    assert result.outcome == "feed_lineage", result
    return result


def test_the_lineage_runs_from_the_file_through_the_elements_to_the_product_and_its_consumers(world):
    result = lineage(world)
    assert result.feed.code == "syn_loadable" and result.file.source_ref == "files/syn_loadable.csv"
    assert result.file.last_received_at is not None
    assert {(c.source_column, c.element_key, c.in_product) for c in result.columns} == {
        ("instr_id", "instrument_id", True), ("trade_date", "price_date", True), ("traded_qty", "volume", True)}
    assert result.product.code == "syn_loadable"
    assert {c.user_id for c in result.consumers} == {RILEY, GRANTEE}
    assert next(c.name for c in result.consumers if c.user_id == RILEY) == "Riley Requester"


def test_a_mapped_element_the_product_does_not_hold_is_not_a_product_column(world):
    from tests.configured import approved_mapping

    approved_mapping(world.session, world.feed.id, "px_close", "close_price")  # mapped, not yet released into the product
    columns = {c.source_column: c.in_product for c in lineage(world).columns}
    assert columns["px_close"] is False and columns["traded_qty"] is True


def test_a_feed_without_a_product_has_a_lineage_with_no_product_and_no_product_columns(world):
    from tests.impact_world import make_feed

    third = make_feed(world, "syn_third")
    result = lineage(world, third)
    assert result.product is None and all(not c.in_product for c in result.columns)


def test_recent_changes_come_from_the_impact_records_newest_first_with_who_approved(world):
    notifier = InAppNotifier(world.session)
    settle_impact(world.session, judge(world.session, world.feed.id, ColumnTypeChanged(column="traded_qty", was="BIGINT", now="VARCHAR")),
                  source="p1", approved_by="dev-backend-team", notifier=notifier)
    settle_impact(world.session, judge(world.session, world.feed.id, FeedPaused()), source="e1", approved_by="dev-operations",
                  notifier=notifier)
    changes = lineage(world).recent_changes
    assert [(c.kind, c.severity, c.approved_by) for c in changes] == [
        ("feed_paused", "changed", "dev-operations"), ("column_type_changed", "breaking", "dev-backend-team")]
    assert changes[1].told == 2 and "BIGINT to VARCHAR" in changes[1].summary


def test_a_feed_with_no_recorded_change_says_so_by_an_empty_list(world):
    assert lineage(world).recent_changes == []


def test_an_unknown_feed_is_a_typed_outcome(world):
    assert feed_lineage(world.session, uuid4(), names=str).outcome == "dependency_target_not_found"


def test_each_element_says_how_many_feeds_and_product_columns_use_it(world):
    usage = glossary_usage(world.session)
    assert usage["volume"].feeds == 2 and usage["volume"].product_columns == 2
    assert "close_price" not in usage  # nothing uses it: no entry, the page says 0


def test_an_element_a_feed_maps_but_its_product_does_not_hold_counts_as_a_feed_only(world):
    from tests.configured import approved_mapping

    approved_mapping(world.session, world.feed.id, "px_close", "close_price")
    usage = glossary_usage(world.session)["close_price"]
    assert (usage.feeds, usage.product_columns) == (1, 0)


def test_reading_the_lineage_writes_nothing_and_calls_no_model(world):
    logged = select(func.count()).select_from(ProposalLogEntry)
    before = world.session.scalar(logged)
    lineage(world)
    glossary_usage(world.session)
    assert world.session.scalar(logged) == before and not world.session.new and not world.session.dirty
