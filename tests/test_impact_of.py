"""Phase 7.23, T2: the impact of a pending change (core/steps/impact_of.py). One test per row of the plan's section 3.
Read only, no model call."""

from __future__ import annotations

import hashlib
from datetime import time
from uuid import uuid4

import pytest
from sqlalchemy import func, select

from core.domain.schedule import ScheduleInput
from core.repositories.glossary import GlossaryRepository
from core.repositories.tables import ProposalLogEntry
from core.steps.glossary_upload import COLUMNS, read_glossary_file, record_upload
from core.steps.impact_of import ImpactRequest, impact_of
from tests.configured import approved_mapping, approved_rule, approved_transformation, go_live
from tests.conftest import dev_user_for
from tests.impact_world import GRANTEE, RILEY, world  # noqa: F401


def judge(world, *changes: dict, feed=None, **kw):
    feed = feed or world.feed
    return impact_of(world.session, ImpactRequest.model_validate({"feed_id": feed.id, "changes": list(changes)}), **kw)


def found(result):
    assert result.outcome == "impact_found", result
    return result


def only(result):
    [item] = found(result).items
    return item


# ---------------------------------------------------------------- columns of the file


def test_a_new_column_is_informational_and_touches_no_column(world):
    item = only(judge(world, {"kind": "column_added", "column": "BEST_FCF"}))
    assert (item.severity, item.columns, item.product_code) == ("informational", [], "syn_loadable")


def test_a_missing_column_a_consumer_has_is_breaking(world):
    item = only(judge(world, {"kind": "column_removed", "column": "TRADED_QTY"}))  # compared in any case
    assert item.severity == "breaking"
    [column] = item.columns
    assert (column.element_key, column.source_column, column.severity) == ("volume", "traded_qty", "breaking")


def test_a_missing_column_nobody_has_is_informational(world):
    assert only(judge(world, {"kind": "column_removed", "column": "extra"})).severity == "informational"


def test_a_type_change_of_a_column_consumers_have_is_breaking(world):
    item = only(judge(world, {"kind": "column_type_changed", "column": "traded_qty", "was": "BIGINT", "now": "VARCHAR"}))
    assert item.severity == "breaking" and "BIGINT to VARCHAR" in item.summary
    assert item.columns[0].element_key == "volume"


def test_a_type_change_of_a_column_nobody_has_is_informational(world):
    item = only(judge(world, {"kind": "column_type_changed", "column": "extra", "was": "BIGINT", "now": "VARCHAR"}))
    assert (item.severity, item.columns) == ("informational", [])


def test_ignoring_a_column_consumers_have_is_breaking(world):
    item = only(judge(world, {"kind": "column_ignored", "column": "instr_id"}))
    assert (item.severity, item.columns[0].element_key) == ("breaking", "instrument_id")


def test_ignoring_a_column_nobody_has_is_informational(world):
    assert only(judge(world, {"kind": "column_ignored", "column": "extra"})).severity == "informational"


def test_a_column_waiting_for_the_glossary_is_informational(world):
    item = only(judge(world, {"kind": "column_waiting_for_glossary", "column": "BEST_FCF"}))
    assert (item.severity, item.columns) == ("informational", [])


# ---------------------------------------------------------------- mappings


def test_mapping_a_column_to_another_element_is_breaking_and_names_both(world):
    item = only(judge(world, {"kind": "mapping_changed", "column": "traded_qty", "element_key": "close_price"}))
    assert item.severity == "breaking"
    assert {(c.element_key, c.severity) for c in item.columns} == {("volume", "breaking"), ("close_price", "informational")}


def test_mapping_a_column_nothing_maps_is_informational(world):
    item = only(judge(world, {"kind": "mapping_changed", "column": "extra", "element_key": "close_price"}))
    assert (item.severity, [c.element_key for c in item.columns]) == ("informational", ["close_price"])


def test_mapping_a_column_to_the_element_it_already_has_is_no_impact(world):
    result = judge(world, {"kind": "mapping_changed", "column": "traded_qty", "element_key": "volume"})
    assert result.outcome == "no_impact" and "already mapped" in result.reason


# ---------------------------------------------------------------- elements


def test_a_data_type_change_of_an_element_is_breaking_for_every_product_that_holds_it(world):
    result = found(impact_of(world.session, ImpactRequest.model_validate(
        {"changes": [{"kind": "element_version_changed", "element_key": "volume", "fields": ["data_type"]}]})))
    assert result.severity == "breaking"
    assert {i.product_code for i in result.items} == {"syn_loadable", "syn_second"}
    assert {i.columns[0].source_column for i in result.items} == {"traded_qty"}


@pytest.mark.parametrize("fields, severity", [(["definition"], "changed"), (["unit"], "changed"),
                                              (["name"], "informational"), (["domain", "aliases"], "informational"),
                                              (["name", "definition"], "changed"), (["name", "data_type"], "breaking")])
def test_an_element_change_takes_the_severity_of_its_worst_field(world, fields, severity):
    result = impact_of(world.session, ImpactRequest.model_validate(
        {"changes": [{"kind": "element_version_changed", "element_key": "volume", "fields": fields}]}))
    assert found(result).severity == severity


def test_an_element_change_with_no_differing_field_is_no_impact(world):
    result = impact_of(world.session, ImpactRequest.model_validate(
        {"changes": [{"kind": "element_version_changed", "element_key": "volume", "fields": []}]}))
    assert result.outcome == "no_impact"


def test_an_element_no_product_holds_is_no_impact(world):
    result = impact_of(world.session, ImpactRequest.model_validate(
        {"changes": [{"kind": "element_version_changed", "element_key": "close_price", "fields": ["data_type"]}]}))
    assert result.outcome == "no_impact" and "No product holds" in result.reason


def upload_row(world, key: str, **change) -> str:
    """The proposal id of one glossary file row: the element `key` with `change` applied."""
    e = GlossaryRepository(world.session).get_current(key)
    fields = {"key": e.key, "name": e.name, "domain": e.domain, "data_type": e.data_type, "definition": e.definition,
              "aliases": ";".join(e.aliases), **change}
    data = (",".join(COLUMNS) + "\n" + ",".join(f'"{fields[c]}"' for c in COLUMNS) + "\n").encode()
    rows = read_glossary_file(data, filename="g.csv", max_bytes=1024 * 1024)
    done = record_upload(world.session, rows=rows, file_name="g.csv", sha256=hashlib.sha256(data).hexdigest(),
                         user=dev_user_for("glossary_owner"))
    return done.rows[0].proposal_id


def test_a_glossary_file_update_row_is_judged_from_its_own_payload(world):
    proposal_id = upload_row(world, "volume", definition="Shares traded, as the exchange reports them.")
    result = impact_of(world.session, ImpactRequest.model_validate(
        {"changes": [{"kind": "glossary_import", "proposal_id": proposal_id}]}))
    assert found(result).severity == "changed" and {i.product_code for i in result.items} == {"syn_loadable", "syn_second"}


def test_a_glossary_file_row_that_changes_the_data_type_is_breaking(world):
    proposal_id = upload_row(world, "volume", data_type="decimal")  # it is an integer today
    result = impact_of(world.session, ImpactRequest.model_validate(
        {"changes": [{"kind": "glossary_import", "proposal_id": proposal_id}]}))
    assert found(result).severity == "breaking"


def test_a_glossary_file_row_for_a_new_element_is_no_impact(world):
    data = (",".join(COLUMNS) + '\n"best_fcf","Best free cash flow","pricing","decimal","Consensus FCF.",""\n').encode()
    done = record_upload(world.session, rows=read_glossary_file(data, filename="g.csv", max_bytes=1024 * 1024),
                         file_name="g.csv", sha256=hashlib.sha256(data).hexdigest(), user=dev_user_for("glossary_owner"))
    result = impact_of(world.session, ImpactRequest.model_validate(
        {"changes": [{"kind": "glossary_import", "proposal_id": done.rows[0].proposal_id}]}))
    assert result.outcome == "no_impact"


def test_an_id_that_is_no_glossary_row_is_a_typed_outcome(world):
    result = impact_of(world.session, ImpactRequest.model_validate(
        {"changes": [{"kind": "glossary_import", "proposal_id": uuid4()}]}))
    assert result.outcome == "impact_target_not_found"


# ---------------------------------------------------------------- a new code version (the next go-live)


def test_a_configuration_identical_to_the_live_one_is_no_impact(world):
    assert judge(world, {"kind": "new_code_version"}).outcome == "no_impact"


def test_a_mapping_the_next_go_live_drops_is_breaking(world):
    approved_mapping(world.session, world.feed.id, "traded_qty", "close_price")  # volume leaves, close_price joins
    item = only(judge(world, {"kind": "new_code_version"}))
    assert item.severity == "breaking"
    assert {(c.element_key, c.severity) for c in item.columns} == {("volume", "breaking"), ("close_price", "informational")}


def test_a_mapping_the_next_go_live_adds_is_informational(world):
    approved_mapping(world.session, world.feed.id, "px_close", "close_price")
    item = only(judge(world, {"kind": "new_code_version"}))
    assert (item.severity, [c.element_key for c in item.columns]) == ("informational", ["close_price"])


def test_a_different_rule_set_is_changed(world):
    approved_rule(world.session, world.feed.id, "another_rule", sql="SELECT _row FROM curated WHERE volume < 0",
                  description="Volume is not negative.")
    assert only(judge(world, {"kind": "new_code_version"})).severity == "changed"


def test_a_different_cleaning_step_is_changed(world):
    approved_transformation(world.session, world.feed.id, "traded_qty", [{"op": "trim"}])
    assert only(judge(world, {"kind": "new_code_version"})).severity == "changed"


def test_after_the_next_go_live_the_same_configuration_is_no_impact_again(world):
    approved_rule(world.session, world.feed.id, "another_rule", sql="SELECT _row FROM curated WHERE volume < 0",
                  description="Volume is not negative.")
    go_live(world.session, world.feed.id)
    assert judge(world, {"kind": "new_code_version"}).outcome == "no_impact"


# ---------------------------------------------------------------- schedule, pause, delete, held, missing, late


def test_changing_a_recurring_feed_to_one_time_is_changed(world):
    item = only(judge(world, {"kind": "schedule_changed", "schedule": {"kind": "one_time"}}))
    assert item.severity == "changed" and len(item.columns) == 3


def test_changing_when_a_recurring_feed_is_expected_is_informational(world):
    schedule = {"kind": "recurring", "frequency": "daily", "expected_time": time(8, 0).isoformat()}
    item = only(judge(world, {"kind": "schedule_changed", "schedule": schedule}))
    assert (item.severity, item.columns) == ("informational", [])


@pytest.mark.parametrize("kind, severity", [("feed_paused", "changed"), ("feed_deleted", "breaking"),
                                            ("load_held", "changed"), ("delivery_missing", "changed")])
def test_a_feed_wide_change_touches_every_column(world, kind, severity):
    item = only(judge(world, {"kind": kind}))
    assert item.severity == severity and {c.element_key for c in item.columns} == {"instrument_id", "price_date", "volume"}


def test_a_late_delivery_is_informational_and_touches_no_column(world):
    item = only(judge(world, {"kind": "delivery_late"}))
    assert (item.severity, item.columns) == ("informational", [])


# ---------------------------------------------------------------- consumers, products, outcomes


def test_the_consumers_are_counted_and_named(world):
    item = only(judge(world, {"kind": "feed_paused"}, names=lambda u: {RILEY: "Riley Requester"}.get(u, u)))
    assert item.consumers.count == 2 and set(item.consumers.user_ids) == {RILEY, GRANTEE}
    assert "Riley Requester" in item.consumers.names


def test_a_product_nobody_consumes_is_still_an_impact_with_a_zero_count(world):
    item = only(judge(world, {"kind": "column_removed", "column": "traded_qty"}, feed=world.second))
    assert item.severity == "breaking" and item.consumers.count == 0


def test_a_feed_without_a_product_is_no_impact_with_the_reason(world):
    from tests.impact_world import make_feed

    third = make_feed(world, "syn_third")
    result = judge(world, {"kind": "feed_paused"}, feed=third)
    assert result.outcome == "no_impact" and "no product yet" in result.reason


def test_several_changes_give_one_report_with_the_worst_severity(world):
    result = found(judge(world, {"kind": "column_added", "column": "BEST_FCF"},
                         {"kind": "column_type_changed", "column": "traded_qty", "was": "BIGINT", "now": "VARCHAR"}))
    assert result.severity == "breaking" and [i.change_kind for i in result.items] == ["column_added", "column_type_changed"]


def test_an_unknown_feed_is_a_typed_outcome(world):
    result = impact_of(world.session, ImpactRequest.model_validate(
        {"feed_id": uuid4(), "changes": [{"kind": "feed_paused"}]}))
    assert result.outcome == "impact_target_not_found"


def test_a_feed_change_without_a_feed_is_a_typed_outcome(world):
    result = impact_of(world.session, ImpactRequest.model_validate({"changes": [{"kind": "feed_paused"}]}))
    assert result.outcome == "impact_target_not_found" and "feed_id" in result.detail


def test_an_unknown_element_is_a_typed_outcome(world):
    result = impact_of(world.session, ImpactRequest.model_validate(
        {"changes": [{"kind": "element_version_changed", "element_key": "nope", "fields": ["name"]}]}))
    assert result.outcome == "impact_target_not_found"


def test_judging_a_change_writes_nothing_and_calls_no_model(world):
    logged = select(func.count()).select_from(ProposalLogEntry)
    before = world.session.scalar(logged)
    judge(world, {"kind": "feed_deleted"}, {"kind": "new_code_version"})
    assert world.session.scalar(logged) == before
    assert not world.session.new and not world.session.dirty
