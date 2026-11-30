"""Phase 7.23, T1: the dependency graph of a feed and of a glossary element (core/steps/impact.py). Read only, no model
call, nothing written."""

from uuid import uuid4

from sqlalchemy import func, select

from core.domain.pattern import RulePattern
from core.repositories.grants import ProductGrantRepository
from core.repositories.tables import ProposalLogEntry
from core.steps import impact
from tests.impact_world import GRANTEE, OWNER, RILEY, world  # noqa: F401


def feed_deps(world, feed=None):
    result = impact.feed_dependencies(world.session, (feed or world.feed).id, now=None)
    assert result.outcome == "feed_dependencies", result
    return result


def test_a_feed_names_its_product_and_the_columns_with_their_source_columns(world):
    deps = feed_deps(world)
    assert (deps.feed.code, deps.product.code) == ("syn_loadable", "syn_loadable")
    assert deps.product.owner_id == OWNER
    assert {(c.element_key, c.source_column) for c in deps.product.columns} == {
        ("instrument_id", "instr_id"), ("price_date", "trade_date"), ("volume", "traded_qty")}
    assert {c.name for c in deps.product.columns} >= {"Volume"}


def test_consumers_are_requesters_and_grant_holders_but_not_the_owner(world):
    deps = feed_deps(world)
    by_user = {c.user_id: c for c in deps.consumers}
    assert set(by_user) == {RILEY, GRANTEE}
    assert any("Daily volume" in r for r in by_user[RILEY].reasons)
    assert any("granted" in r for r in by_user[GRANTEE].reasons)
    assert OWNER not in by_user


def test_a_revoked_grant_is_not_a_consumer_and_a_role_grant_is_a_role_not_a_person(world):
    grants = ProductGrantRepository(world.session)
    grants.record(product_id=world.product.id, subject_type="user", subject=GRANTEE, action="revoke", decided_by=OWNER)
    grants.record(product_id=world.product.id, subject_type="role", subject="data_steward", action="grant", decided_by=OWNER)
    deps = feed_deps(world)
    assert {c.user_id for c in deps.consumers} == {RILEY}
    assert deps.granted_roles == ["data_steward"]


def test_a_person_who_both_asked_and_was_granted_is_one_consumer(world):
    ProductGrantRepository(world.session).record(product_id=world.product.id, subject_type="user", subject=RILEY,
                                                  action="grant", decided_by=OWNER)
    deps = feed_deps(world)
    [riley] = [c for c in deps.consumers if c.user_id == RILEY]
    assert len(riley.reasons) == 2


def test_other_feeds_that_share_an_element_are_listed_with_the_elements(world):
    deps = feed_deps(world)
    [shared] = deps.shared_with
    assert shared.feed.code == "syn_second"
    assert shared.element_keys == ["instrument_id", "price_date", "volume"]


def test_reports_that_name_the_feed_are_listed_newest_first(world):
    from datetime import date

    from core.repositories.reports import ReportRepository

    reports = ReportRepository(world.session)
    for day, codes in ((1, ["syn_loadable"]), (2, ["syn_second"]), (3, ["syn_loadable", "syn_second"])):
        reports.add(kind="daily", subject_id=OWNER, role="data_owner", period_start=date(2026, 11, day),
                    period_end=date(2026, 11, day + 1),
                    numbers={"feeds": [{"feed_code": c} for c in codes]}, narrative=None, narrative_status="none",
                    narrative_note=None, narrative_log_id=None, generated_by="test")
    deps = feed_deps(world)
    assert [r.period_start for r in deps.reports] == [date(2026, 11, 3), date(2026, 11, 1)]


def test_patterns_of_the_feed_are_listed(world, monkeypatch):
    # analyse_failures has its own tests (7.15); here only that this module reads it for this feed alone
    seen = {}

    def fake(session, *, feed_ids, as_of, window_days, min_loads):
        seen["feed_ids"] = list(feed_ids)
        return [RulePattern(feed_id=world.feed.id, feed_code="syn_loadable", rule_key="volume_limit", dimension="weekday",
                            value="Monday", failing_loads=3, loads_in_window=3, evidence=[])], []

    monkeypatch.setattr(impact, "analyse_failures", fake)
    deps = feed_deps(world)
    assert seen["feed_ids"] == [world.feed.id]
    [pattern] = deps.patterns
    assert (pattern.rule_key, pattern.dimension, pattern.value, pattern.failing_loads) == (
        "volume_limit", "weekday", "Monday", 3)


def test_a_feed_without_a_product_still_names_who_waits_for_it(world):
    from tests.configured import onboarding_requirement
    from tests.impact_world import make_feed

    third = make_feed(world, "syn_third")
    onboarding_requirement(world.session, third.id, title="Waiting", elements=["volume"], requester="dev-operator")
    deps = feed_deps(world, third)
    assert deps.product is None
    assert [c.user_id for c in deps.consumers] == ["dev-operator"]


def test_an_unknown_feed_is_a_typed_outcome_not_an_error(world):
    result = impact.feed_dependencies(world.session, uuid4(), now=None)
    assert result.outcome == "dependency_target_not_found"


def test_an_element_names_every_feed_that_maps_it_and_every_product_column_on_it(world):
    result = impact.element_dependencies(world.session, "volume")
    assert result.outcome == "element_dependencies"
    assert result.element.key == "volume"
    assert {(f.feed.code, f.source_column) for f in result.feeds} == {("syn_loadable", "traded_qty"),
                                                                       ("syn_second", "traded_qty")}
    assert {(c.product_code, c.feed_code, c.shown) for c in result.product_columns} == {
        ("syn_loadable", "syn_loadable", True), ("syn_second", "syn_second", True)}


def test_an_element_nobody_maps_has_empty_lists(world):
    result = impact.element_dependencies(world.session, "close_price")
    assert result.outcome == "element_dependencies" and result.feeds == [] and result.product_columns == []


def test_an_unknown_element_is_a_typed_outcome(world):
    assert impact.element_dependencies(world.session, "no_such_element").outcome == "dependency_target_not_found"


def test_reading_dependencies_writes_nothing_and_calls_no_model(world):
    logged = select(func.count()).select_from(ProposalLogEntry)
    before = world.session.scalar(logged)
    feed_deps(world)
    impact.element_dependencies(world.session, "volume")
    assert world.session.scalar(logged) == before
    assert not world.session.new and not world.session.dirty
