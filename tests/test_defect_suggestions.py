"""Phase 7.25 T4: suggested defects (plan docs/plans/phase-7.25.md, assumption 15). Code only, no model call.

Four things are suggested for a registered or paused feed: a group referred to the provider, a recurring pattern, a feed that missed
2 or more deliveries in 7 days, and a rule that failed 3 or more loads in a row. A suggestion is hidden while a defect is open on
its source and once it is dismissed for that source and marker; a newer occurrence has a new marker and may be suggested again.
Raising from a suggestion is the ordinary raise.
"""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from sqlalchemy import func, select

from core.repositories.defects import DefectRepository
from core.repositories.tables import ProposalLogEntry
from core.steps.defect_suggestions import (
    AlreadyDismissed,
    NoSuggestions,
    SuggestionDismissed,
    SuggestionsFound,
    dismiss_suggestion,
    suggest_defects,
)
from core.steps.defects import Raised, raise_defect
from ports.config import Settings
from ports.notify.inapp import InAppNotifier
from tests.configured import VOLUME_RULE, certified_load
from tests.conftest import dev_user_for
from tests.reporting import loaded_on
from tests.test_exception_fixes import a_held_load_with_three_kinds_of_group, agent, propose  # noqa: F401
from tests.test_exception_manager import approve
from tests.test_exceptions_view import world  # noqa: F401 (world is a fixture)

STEWARD, BACKEND = dev_user_for("data_steward"), dev_user_for("backend_team")
MANAGER = dev_user_for("exception_manager")  # phase 7.26: moving a defect is the exception manager's
SETTINGS = Settings(_env_file=None)
NOW = datetime(2026, 11, 30, 12, tzinfo=UTC)


def at(day: int, hour: int = 8) -> datetime:
    return datetime(2026, 11, day, hour, tzinfo=UTC)


def suggested(world, now=NOW, **kw):
    return suggest_defects(world.session, settings=SETTINGS, now=now, **kw)


def of_kind(result, kind):
    assert isinstance(result, (SuggestionsFound, NoSuggestions)), result
    return [] if isinstance(result, NoSuggestions) else [s for s in result.suggestions if s.source_kind == kind]


def dismiss(world, s, *, user=STEWARD):
    return dismiss_suggestion(world.session, user=user, source_kind=s.source_kind, source_ref=s.source_ref, marker=s.marker, note="known")


def raise_from(world, s, now=NOW):
    return raise_defect(world.session, user=BACKEND, source_kind=s.source_kind, source_ref=s.source_ref, title=s.title,
                        description=s.reason, notifier=InAppNotifier(world.session), settings=SETTINGS, now=now)


def referral(world, agent):
    held = a_held_load_with_three_kinds_of_group(world)
    propose(world, agent, held.id)
    approve(world, held.id, [VOLUME_RULE], MANAGER)  # the volume group is referred to the provider


def failing_loads(world, days, rule="r", flags=3, **kw):
    return [loaded_on(world.session, world.feed, world.live.id, at(d), flags={rule: flags}, **kw) for d in days]


# ---------------------------------------------------------------- nothing, and the four rules


def test_a_feed_with_nothing_to_suggest_gives_a_typed_answer(world):
    assert isinstance(suggested(world), NoSuggestions)


def test_a_group_referred_to_the_provider_is_suggested_with_its_reason(world, agent):
    referral(world, agent)
    [s] = of_kind(suggested(world), "provider_referral")
    assert s.source_ref == f"{world.feed}|{VOLUME_RULE}|9" and (s.feed_code, s.rule_key) == ("syn_exceptions", VOLUME_RULE)
    assert "provider" in s.reason and s.title and s.marker == ""


def test_a_recurring_pattern_is_suggested(world):
    for day in (2, 9, 16):  # Mondays
        loaded_on(world.session, world.feed, world.live.id, at(day), flags={"price_not_negative": 2})
    loaded_on(world.session, world.feed, world.live.id, at(23), flags={})
    [s] = of_kind(suggested(world), "recurring_pattern")
    assert s.source_ref == f"{world.feed}|price_not_negative|weekday|Monday" and "3 of 4" in s.reason


def test_two_missed_deliveries_in_a_week_are_suggested_and_one_is_not(world):
    certified_load(world.session, world.feed, "released", received_at=at(20))  # the feed's own schedule: daily at 06:30
    assert of_kind(suggested(world, now=datetime(2026, 11, 21, 12, tzinfo=UTC)), "delivery") == []  # one missed (the 21st)
    [s] = of_kind(suggested(world, now=datetime(2026, 11, 25, 12, tzinfo=UTC)), "delivery")  # the 21st to the 25th
    assert s.source_ref == f"{world.feed}|missed" and "5 expected deliveries" in s.reason
    assert s.marker == "2026-11-25T06:30:00+00:00"  # the newest missed delivery


def test_a_rule_failing_three_loads_in_a_row_is_suggested_and_two_is_not(world):
    failing_loads(world, (3, 4))
    assert of_kind(suggested(world), "rule_failure") == []
    loaded_on(world.session, world.feed, world.live.id, at(5), flags={"r": 3})
    [s] = of_kind(suggested(world), "rule_failure")
    assert s.source_ref == f"{world.feed}|r" and "3 loads in a row" in s.reason
    assert s.marker == str(_newest_load(world))  # the newest failing load: a later one makes a new suggestion


def _newest_load(world):
    from sqlalchemy import text

    return world.session.execute(text("SELECT id FROM loads WHERE feed_id = :f AND purpose = 'scheduled' "
                                      "ORDER BY received_at DESC LIMIT 1"), {"f": world.feed}).scalar_one()


def test_a_run_a_clean_load_broke_is_not_a_run(world):
    failing_loads(world, (3, 4))
    loaded_on(world.session, world.feed, world.live.id, at(5), flags={})
    loaded_on(world.session, world.feed, world.live.id, at(6), flags={"r": 3})
    assert of_kind(suggested(world), "rule_failure") == []  # one load since the clean one


def test_what_a_waiver_takes_off_a_rules_failures_is_taken_off_the_run():
    """A certification's waived counts are rows a person waived (7.14): counted as unflagged, so they are not failures. The
    certification's counts come only from the database's own recount, so the arithmetic is checked on its own; the page's
    verify helper and recurrence use the same function."""
    from core.steps.defect_sources import flagged_after_waivers

    assert flagged_after_waivers({"r": 3}, {"r": 3}, "r") == 0
    assert flagged_after_waivers({"r": 3}, {"r": 1}, "r") == 2
    assert flagged_after_waivers({}, {"r": 1}, "r") == 0
    assert flagged_after_waivers({"r": 3}, {}, "other") == 0


# ---------------------------------------------------------------- hidden while open, dismissed once, shown again for a newer marker


def test_a_suggestion_is_hidden_while_a_defect_is_open_on_its_source_and_back_when_it_closes(world):
    from core.steps.defects import move_defect

    failing_loads(world, (3, 4, 5))
    [s] = of_kind(suggested(world), "rule_failure")
    done = raise_from(world, s)
    assert isinstance(done, Raised)
    assert of_kind(suggested(world), "rule_failure") == []
    move_defect(world.session, user=MANAGER, defect_id=done.defect.id, to="rejected", note="not ours", notifier=InAppNotifier(world.session))
    assert len(of_kind(suggested(world), "rule_failure")) == 1


def test_a_dismissal_is_recorded_and_the_same_suggestion_is_not_shown_again(world):
    failing_loads(world, (3, 4, 5))
    [s] = of_kind(suggested(world), "rule_failure")
    done = dismiss(world, s)
    assert isinstance(done, SuggestionDismissed) and (done.source_kind, done.source_ref, done.marker) == (
        "rule_failure", s.source_ref, s.marker)
    assert DefectRepository(world.session).dismissed("rule_failure", s.source_ref) == {s.marker}
    assert of_kind(suggested(world), "rule_failure") == []
    again = dismiss(world, s)
    assert isinstance(again, AlreadyDismissed)
    assert len(DefectRepository(world.session).dismissed_markers()) == 1


def test_a_newer_occurrence_has_a_new_marker_and_is_suggested_again(world):
    failing_loads(world, (3, 4, 5))
    [first] = of_kind(suggested(world), "rule_failure")
    dismiss(world, first)
    loaded_on(world.session, world.feed, world.live.id, at(6), flags={"r": 3})
    [second] = of_kind(suggested(world), "rule_failure")
    assert second.source_ref == first.source_ref and second.marker != first.marker


def test_a_referral_dismissed_stays_dismissed(world, agent):
    referral(world, agent)
    [s] = of_kind(suggested(world), "provider_referral")
    dismiss(world, s)
    assert of_kind(suggested(world), "provider_referral") == []


def test_a_dismissal_by_anyone_is_recorded_with_who_and_the_note(world):
    from sqlalchemy import text

    failing_loads(world, (3, 4, 5))
    [s] = of_kind(suggested(world), "rule_failure")
    dismiss(world, s, user=BACKEND)
    row = world.session.execute(text("SELECT dismissed_by, note FROM defect_dismissals")).one()
    assert tuple(row) == (BACKEND.id, "known")


# ---------------------------------------------------------------- raising from a suggestion is the ordinary raise


@pytest.mark.parametrize("kind", ["provider_referral", "recurring_pattern", "delivery", "rule_failure"])
def test_each_suggestion_can_be_raised_and_then_is_hidden(world, agent, kind):
    if kind == "provider_referral":
        referral(world, agent)
    elif kind == "recurring_pattern":
        for day in (2, 9, 16):
            loaded_on(world.session, world.feed, world.live.id, at(day), flags={"price_not_negative": 2})
        loaded_on(world.session, world.feed, world.live.id, at(23), flags={})
    elif kind == "delivery":
        certified_load(world.session, world.feed, "released", received_at=at(20))
    else:
        failing_loads(world, (3, 4, 5))
    now = datetime(2026, 11, 25, 12, tzinfo=UTC) if kind == "delivery" else NOW
    [s] = of_kind(suggested(world, now=now), kind)
    done = raise_from(world, s, now=now)
    assert isinstance(done, Raised), done
    assert (done.defect.source_kind, done.defect.source_ref) == (s.source_kind, s.source_ref)
    assert of_kind(suggested(world, now=now), kind) == []


def test_suggesting_calls_no_model(world):
    failing_loads(world, (3, 4, 5))
    before = world.session.scalar(select(func.count()).select_from(ProposalLogEntry))
    suggested(world)
    assert world.session.scalar(select(func.count()).select_from(ProposalLogEntry)) == before
