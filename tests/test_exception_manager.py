"""Phase 7.24 T1: the Exception manager's read (plan docs/plans/phase-7.24.md, assumptions 1 to 11). Read only.

One row per exception group of every held scheduled load. The seven statuses come from real rows: a held load, the agent's
fixes, a steward's and an owner's decisions, and a rerun that is still held or released. No model call is added: the only
model call here is the existing ExceptionFixAgent, through propose() of tests/test_exception_fixes.py.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import func, select

from core.repositories.tables import ProposalLogEntry
from core.steps import exception_manager as manager
from core.steps.exception_manager import (
    OPEN_STATUSES,
    STATUSES,
    ExceptionsFound,
    FeedNotFound,
    NoExceptions,
    group_status,
    list_exceptions,
)
from core.steps.exceptions import decide_exception_fixes, load_exceptions
from core.repositories.feeds import FeedRepository
from tests.configured import VOLUME_RULE, certified_load, volume_csv
from tests.conftest import dev_user_for
from tests.onboarded import registered_feed
from tests.test_exception_fixes import (  # noqa: F401 (agent is a fixture)
    ID_RULE,
    NEGATIVE_RULE,
    a_held_load_with_three_kinds_of_group,
    agent,
    propose,
)
from tests.test_exception_rerun import rerun, template, waived  # noqa: F401 (template is an autouse fixture)
from tests.test_exceptions_view import deliver, world  # noqa: F401 (world is a fixture)

STEWARD, OWNER = dev_user_for("exception_manager"), dev_user_for("data_owner")  # 7.26: the name is 7.14's


def listed(world, **filters):
    found = list_exceptions(world.session, **filters)
    assert isinstance(found, ExceptionsFound), found
    return found


def by_rule(found: ExceptionsFound):
    return {g.rule_key: g for g in found.groups}


def approve(world, load_id, rules, user):
    keys = [g.group_key for g in load_exceptions(world.session, load_id).groups if g.rule_key in rules]
    return decide_exception_fixes(world.session, load_id=load_id, group_keys=keys, user=user, decision="approved")


# ---------------------------------------------------------------- the status of a group


def test_the_status_names_are_the_owners_seven():
    assert STATUSES == ("open", "fix_proposed", "waiting_owner", "referred_to_provider", "resolved", "rerun_held",
                        "rerun_released")
    assert OPEN_STATUSES == ("open", "fix_proposed", "waiting_owner", "referred_to_provider")


@pytest.mark.parametrize("state, released, held, expected", [
    ("open", False, False, "open"),
    ("fix_pending", False, False, "fix_proposed"),
    ("waiting_for_owner", False, False, "waiting_owner"),
    ("referred", False, False, "referred_to_provider"),
    ("waived", False, False, "resolved"),
    ("transformation_approved", False, False, "resolved"),
    ("waived", False, True, "rerun_held"),
    ("transformation_approved", False, True, "rerun_held"),
    ("open", False, True, "open"),  # a rerun still held leaves an unfixed group where it was
    ("referred", False, True, "referred_to_provider"),
    ("open", True, False, "rerun_released"),  # a released rerun closes the whole load
    ("waived", True, True, "rerun_released"),
])
def test_group_status_by_the_groups_own_state_and_the_reruns_of_its_load(state, released, held, expected):
    assert group_status(state, rerun_released=released, rerun_held=held) == expected


def test_a_held_load_shows_each_status_as_its_groups_are_fixed_and_decided(world, agent):
    held = a_held_load_with_three_kinds_of_group(world)
    first = listed(world)
    assert {g.rule_key for g in first.groups} == {VOLUME_RULE, NEGATIVE_RULE, ID_RULE}
    assert {g.status for g in first.groups} == {"open"}
    assert {(g.next_role, g.next_person) for g in first.groups} == {("exception_manager", None)}

    propose(world, agent, held.id)
    proposed = by_rule(listed(world))
    assert {g.status for g in proposed.values()} == {"fix_proposed"}
    assert {g.next_role for g in proposed.values()} == {"exception_manager"}

    approve(world, held.id, [VOLUME_RULE, NEGATIVE_RULE, ID_RULE], STEWARD)
    steward_done = by_rule(listed(world))
    assert steward_done[VOLUME_RULE].status == "referred_to_provider"
    assert steward_done[NEGATIVE_RULE].status == "waiting_owner"
    assert (steward_done[NEGATIVE_RULE].next_role, steward_done[NEGATIVE_RULE].next_person) == ("data_owner", "dev-data-owner")
    assert ID_RULE not in steward_done  # resolved: hidden unless asked for
    resolved = by_rule(listed(world, status="resolved"))
    assert set(resolved) == {ID_RULE} and resolved[ID_RULE].status == "resolved"

    approve(world, held.id, [NEGATIVE_RULE], OWNER)
    assert set(by_rule(listed(world))) == {VOLUME_RULE}
    assert {g.rule_key for g in listed(world, status="resolved").groups} == {NEGATIVE_RULE, ID_RULE}


def test_a_group_shows_its_fix_and_the_decisions_so_far(world, agent):
    held = a_held_load_with_three_kinds_of_group(world)
    propose(world, agent, held.id)
    approve(world, held.id, [NEGATIVE_RULE], STEWARD)
    group = by_rule(listed(world))[NEGATIVE_RULE]
    assert group.fix is not None and group.fix.action == "waive" and group.fix.required_approver_roles == [
        "exception_manager", "data_owner"]
    assert [(d.step, d.role, d.decided_by, d.decision) for d in group.decisions] == [
        (1, "exception_manager", "dev-exceptions", "approved")]
    assert group.samples and group.samples[0].values and group.rows_flagged == 1
    assert group.load_id == held.id and group.product_code is None


def test_a_rerun_still_held_makes_the_fixed_groups_rerun_held_and_leaves_the_rest(world):
    held = a_held_load_with_three_kinds_of_group(world)
    waived(world, held.id, VOLUME_RULE)
    waived(world, held.id, NEGATIVE_RULE)
    _, (_, finished) = rerun(world, held)
    assert finished.run.load.status == "held"
    found = listed(world)
    old = {g.rule_key: g.status for g in found.groups if g.load_id == held.id}
    assert old == {VOLUME_RULE: "rerun_held", NEGATIVE_RULE: "rerun_held", ID_RULE: "open"}
    new = [g for g in found.groups if g.load_id == finished.run.load.id]
    assert [(g.rule_key, g.status) for g in new] == [(ID_RULE, "open")]  # the new held load has its own open group
    assert {g.next_role for g in found.groups if g.status == "rerun_held"} == {"exception_manager"}
    assert found.counts.by_status["rerun_held"] == 2 and found.counts.by_status["open"] == 2


def test_a_rerun_that_was_released_closes_every_group_of_its_load(world):
    held = deliver(world, volume_csv(10, 2))
    waived(world, held.id, VOLUME_RULE)
    rerun(world, held)  # released
    nothing = list_exceptions(world.session)
    assert isinstance(nothing, NoExceptions) and nothing.reason == "nothing_matches_the_filters"
    assert nothing.counts.by_status["rerun_released"] == 1
    closed = listed(world, status="rerun_released")
    assert [(g.rule_key, g.status, g.next_role) for g in closed.groups] == [(VOLUME_RULE, "rerun_released", None)]


# ---------------------------------------------------------------- the empty answers


def test_no_held_load_is_a_typed_answer_with_zero_counts(world):
    deliver(world, volume_csv(10, 0))  # released: nothing is held
    nothing = list_exceptions(world.session)
    assert isinstance(nothing, NoExceptions) and nothing.reason == "no_held_load_has_exceptions"
    assert set(nothing.counts.by_status) == set(STATUSES) and sum(nothing.counts.by_status.values()) == 0


def test_an_unknown_feed_is_a_typed_answer(world):
    answer = list_exceptions(world.session, feed="no_such_feed")
    assert isinstance(answer, FeedNotFound) and answer.feed == "no_such_feed"


# ---------------------------------------------------------------- the filters, the counts and the paging


def two_feeds(world):
    """The world's own held load (3 groups) and a second registered feed with a held load of one group."""
    own = a_held_load_with_three_kinds_of_group(world)
    other = FeedRepository(world.session).create_candidate(code="syn_second_held", name="Second held")
    registered_feed(world.session, other.id, scheduled=False)
    second = certified_load(world.session, other.id, "held", rows=10)
    return own, other, second


def test_filters_by_feed_id_or_code_by_rule_and_by_status(world):
    own, other, second = two_feeds(world)
    assert len(listed(world).groups) == 4
    assert {g.feed_code for g in listed(world, feed=str(other.id)).groups} == {"syn_second_held"}
    assert {g.feed_code for g in listed(world, feed="syn_exceptions").groups} == {"syn_exceptions"}
    assert [g.rule_key for g in listed(world, rule=NEGATIVE_RULE).groups] == [NEGATIVE_RULE]
    assert len(listed(world, status="open").groups) == 4
    answer = list_exceptions(world.session, status="resolved")
    assert isinstance(answer, NoExceptions) and answer.reason == "nothing_matches_the_filters"
    assert answer.counts.by_status["open"] == 4  # the chips stay whole whatever the status filter


def test_a_load_filter_lists_one_held_loads_groups_and_names_each_load(world):
    own, other, second = two_feeds(world)
    both = listed(world)
    loads = {c.load_id: c for c in both.counts.by_load}
    assert set(loads) == {own.id, second.id}
    assert loads[own.id].feed_code == "syn_exceptions" and loads[own.id].groups == 3 and loads[own.id].version >= 1
    assert loads[own.id].received_at == own.received_at
    one = listed(world, load=str(second.id))
    assert {g.load_id for g in one.groups} == {second.id} and len(one.groups) == 1
    assert [c.load_id for c in one.counts.by_load] == [second.id]
    answer = list_exceptions(world.session, load="00000000-0000-4000-8000-000000000000")
    assert isinstance(answer, NoExceptions) and answer.reason == "nothing_matches_the_filters"
    assert isinstance(list_exceptions(world.session, load="not-a-uuid"), NoExceptions)


def test_the_counts_are_by_status_by_feed_and_by_rule(world):
    own, other, second = two_feeds(world)
    counts = listed(world).counts
    assert counts.by_status["open"] == 4 and sum(counts.by_status.values()) == 4
    assert {(c.feed_code, c.groups) for c in counts.by_feed} == {("syn_exceptions", 3), ("syn_second_held", 1)}
    assert {c.rule_key: c.groups for c in counts.by_rule} == {VOLUME_RULE: 1, NEGATIVE_RULE: 1, ID_RULE: 1, "synthetic_rule": 1}
    narrowed = listed(world, feed="syn_exceptions").counts
    assert narrowed.by_status["open"] == 3 and [c.feed_code for c in narrowed.by_feed] == ["syn_exceptions"]


def test_age_is_whole_days_from_the_first_load_of_the_chain_and_the_filter_is_strictly_older(world):
    held = a_held_load_with_three_kinds_of_group(world)
    first = listed(world)
    assert {g.age_days for g in first.groups} == {0}
    later = datetime.now(UTC) + timedelta(days=3, hours=1)
    aged = listed(world, now=later)
    assert {g.age_days for g in aged.groups} == {3} and aged.groups[0].first_seen <= later
    assert len(listed(world, age=2, now=later).groups) == 3  # more than 2 days
    assert isinstance(list_exceptions(world.session, age=3, now=later), NoExceptions)  # 3 is not more than 3
    assert held.id == aged.groups[0].load_id


def test_a_rerun_chain_keeps_the_age_of_its_first_load(world):
    held = a_held_load_with_three_kinds_of_group(world)
    waived(world, held.id, VOLUME_RULE)
    waived(world, held.id, NEGATIVE_RULE)
    _, (_, finished) = rerun(world, held)
    later = datetime.now(UTC) + timedelta(days=5, hours=1)
    found = listed(world, now=later)
    new = next(g for g in found.groups if g.load_id == finished.run.load.id)
    assert new.age_days == 5  # the rerun's own group is as old as the file it came from


def test_paging_is_by_page_oldest_first_with_the_total(world, monkeypatch):
    monkeypatch.setattr(manager, "PAGE_SIZE", 2)
    two_feeds(world)
    one, two = listed(world, page=1), listed(world, page=2)
    assert (one.page, one.page_size, one.total, len(one.groups), len(two.groups)) == (1, 2, 4, 2, 2)
    assert {g.group_key + str(g.load_id) for g in one.groups}.isdisjoint({g.group_key + str(g.load_id) for g in two.groups})
    past = list_exceptions(world.session, page=3)
    assert isinstance(past, NoExceptions) and past.reason == "nothing_matches_the_filters"


def test_the_rule_and_the_product_and_the_consumers_come_with_the_row(world):
    own, other, second = two_feeds(world)
    rows = by_rule(listed(world, feed="syn_exceptions"))
    assert rows[NEGATIVE_RULE].rule_id is not None and rows[NEGATIVE_RULE].description == "Volume is not negative."
    assert all(g.consumers == 0 for g in rows.values()) and all(g.feed_code == "syn_exceptions" for g in rows.values())
    synthetic = listed(world, feed="syn_second_held").groups[0]
    assert synthetic.rule_id is None and synthetic.elements == []  # a rule that is no longer current has no Show rows


def test_listing_writes_nothing_and_calls_no_model(world):
    a_held_load_with_three_kinds_of_group(world)
    calls = world.session.scalar(select(func.count()).select_from(ProposalLogEntry))
    listed(world)
    assert isinstance(list_exceptions(world.session, status="resolved"), NoExceptions)
    assert world.session.scalar(select(func.count()).select_from(ProposalLogEntry)) == calls
