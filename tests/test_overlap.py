"""Phase 7.23, T6: before "Create the feed", the file's columns are compared with what existing feeds already load, and its
SHA-256 with the files already received (core/steps/overlap.py). It never blocks, never calls a model, writes nothing."""

from __future__ import annotations

import hashlib

from sqlalchemy import func, select

from core.repositories.tables import ProposalLogEntry
from core.steps.overlap import overlap_of
from tests.configured import approved_mapping, volume_csv
from tests.impact_world import make_feed, world  # noqa: F401


def overlap(world, columns, sha256=None):
    return overlap_of(world.session, columns=columns, sha256=sha256)


def test_columns_that_a_feed_loads_under_its_own_names_are_counted(world):
    result = overlap(world, ["instr_id", "trade_date", "traded_qty", "note"])
    assert result.outcome == "overlap_found"
    first = result.feeds[0]
    assert (first.percent, first.matched_count, first.column_count) == (75, 3, 4)
    assert {(m.column, m.element_key) for m in first.matched} == {
        ("instr_id", "instrument_id"), ("trade_date", "price_date"), ("traded_qty", "volume")}
    assert first.product_code in ("syn_loadable", "syn_second")


def test_columns_named_like_the_glossary_elements_a_feed_maps_are_counted_too(world):
    result = overlap(world, ["Instrument ID", "Price date", "Volume", "Sector"])
    assert result.outcome == "overlap_found" and result.feeds[0].percent == 75
    assert {m.element_key for m in result.feeds[0].matched} == {"instrument_id", "price_date", "volume"}


def test_a_column_that_looks_like_an_element_no_feed_maps_is_not_loaded_data(world):
    result = overlap(world, ["close_price", "traded_qty"])  # close_price is in the glossary, but nobody maps it
    assert result.outcome == "overlap_found" and result.feeds[0].matched_count == 1


def test_feeds_come_best_first_and_at_most_three(world):
    third = make_feed(world, "syn_third")
    approved_mapping(world.session, third.id, "px_close", "close_price")
    approved_mapping(world.session, third.id, "px_open", "open_price")
    fourth = make_feed(world, "syn_fourth")
    approved_mapping(world.session, fourth.id, "px_close", "close_price")
    result = overlap(world, ["instr_id", "trade_date", "traded_qty", "px_close", "px_open"])
    assert [(f.feed_code, f.percent) for f in result.feeds] == [("syn_third", 100), ("syn_fourth", 80), ("syn_loadable", 60)]


def test_a_feed_with_no_product_is_listed_without_one(world):
    third = make_feed(world, "syn_third")  # registered and mapped, never released
    result = overlap(world, ["instr_id"])
    by_code = {f.feed_code: f for f in result.feeds}
    assert by_code["syn_third"].product_code is None and by_code["syn_loadable"].product_code == "syn_loadable"


def test_nothing_in_common_is_no_overlap(world):
    assert overlap(world, ["Zebra", "Giraffe"]).outcome == "no_overlap"


def test_the_same_file_already_received_is_flagged_for_every_feed_that_has_it(world):
    sha = hashlib.sha256(volume_csv(10, 0).encode()).hexdigest()  # what the world's deliveries were
    result = overlap(world, ["Zebra"], sha)
    assert result.outcome == "overlap_found" and result.feeds == []
    assert {s.feed_code for s in result.same_file} == {"syn_loadable", "syn_second"}
    assert all(s.received_at is not None for s in result.same_file)


def test_a_file_a_feed_stored_but_has_not_loaded_yet_is_found_by_reading_the_stored_file(world):
    from core.repositories.source_fetches import SourceFetchRepository

    third = make_feed(world, "syn_third")
    data = b"instr_id,trade_date,traded_qty\nsyn-1,2026-11-02,5\n"
    world.blobs.put("raw/third/first.csv", data)
    SourceFetchRepository(world.session).record(feed_id=third.id, outcome="fetched", blob_ref="raw/third/first.csv",
                                                size_bytes=len(data))
    result = overlap_of(world.session, columns=["Zebra"], sha256=hashlib.sha256(data).hexdigest(), blob_store=world.blobs)
    assert [s.feed_code for s in result.same_file] == ["syn_third"]
    without = overlap_of(world.session, columns=["Zebra"], sha256=hashlib.sha256(data).hexdigest())  # no store: loads only
    assert without.outcome == "no_overlap"


def test_a_different_file_is_not_the_same_file(world):
    assert overlap(world, ["instr_id"], hashlib.sha256(b"something else").hexdigest()).same_file == []


def test_overlap_and_the_same_file_are_reported_together(world):
    sha = hashlib.sha256(volume_csv(10, 0).encode()).hexdigest()
    result = overlap(world, ["instr_id", "trade_date", "traded_qty"], sha)
    assert result.feeds[0].percent == 100 and len(result.same_file) == 2


def test_judging_a_file_writes_nothing_and_calls_no_model(world):
    logged = select(func.count()).select_from(ProposalLogEntry)
    before = world.session.scalar(logged)
    overlap(world, ["instr_id", "trade_date"], "0" * 64)
    assert world.session.scalar(logged) == before and not world.session.new and not world.session.dirty
