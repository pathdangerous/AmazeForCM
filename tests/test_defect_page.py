"""Phase 7.25 T5: what the Defects page reads (plan docs/plans/phase-7.25.md, assumptions 12, 16, 17 and 18). Read only.

The SLA is raised + the days of the current severity; a fixed defect whose feed released a load that passes its rule shows "next
load passed"; a closed defect whose source shows again shows "recurred". Typed answers: defects_found | no_defects,
defect_found | defect_not_found.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from core.repositories.defects import DefectRepository
from core.steps.defect_page import (
    DefectFound,
    DefectsFound,
    NoDefects,
    defect_detail,
    list_defects,
    open_defect_counts,
)
from core.steps.defects import (
    DefectNotFoundResult,
    Raised,
    assign_defect,
    comment_defect,
    move_defect,
    raise_defect,
    reopen_defect,
    set_defect_severity,
)
from ports.config import Settings
from ports.identity.dev import DevIdentity
from ports.notify.inapp import InAppNotifier
from tests.conftest import dev_user_for
from tests.reporting import loaded_on
from tests.test_exceptions_view import world  # noqa: F401 (world is a fixture)

BACKEND, STEWARD, OWNER = dev_user_for("backend_team"), dev_user_for("data_steward"), dev_user_for("data_owner")
MANAGER = dev_user_for("exception_manager")  # phase 7.26: assign, move, severity and reopen are the exception manager's
SETTINGS = Settings(_env_file=None)
LOOKUP = DevIdentity().get_user


def soon(hours: float = 1) -> datetime:
    return datetime.now(UTC) + timedelta(hours=hours)


def manual(world, *, title="Prices are stale", severity="medium", feed=True, **kw) -> Raised:
    done = raise_defect(world.session, user=BACKEND, source_kind="manual", source_ref=None, title=title, description="Details.",
                        severity=severity, feed=str(world.feed) if feed else None, notifier=InAppNotifier(world.session),
                        settings=SETTINGS, **kw)
    assert isinstance(done, Raised), done
    return done


def failing_source(world, days=(3, 4, 5), rule="r") -> Raised:
    for day in days:
        loaded_on(world.session, world.feed, world.live.id, datetime(2026, 11, day, 8, tzinfo=UTC), flags={rule: 3})
    done = raise_defect(world.session, user=BACKEND, source_kind="rule_failure", source_ref=f"{world.feed}|{rule}", title="r fails",
                        description="It fails.", notifier=InAppNotifier(world.session), settings=SETTINGS,
                        now=datetime(2026, 11, 6, tzinfo=UTC))
    assert isinstance(done, Raised), done
    return done


def step(world, defect, to, *, user=MANAGER, **kw):
    return move_defect(world.session, user=user, defect_id=defect.id, to=to, note=kw.pop("note", None),
                       notifier=InAppNotifier(world.session), **kw)


def walk(world, defect, upto):
    assign_defect(world.session, user=MANAGER, defect_id=defect.id, assignee=STEWARD.id, lookup=LOOKUP,
                  notifier=InAppNotifier(world.session))
    for to in ("in_progress", "fixed", "verified", "closed"):
        if upto == "assigned":
            break
        step(world, defect, to)
        if to == upto:
            break


def listed(world, **kw) -> DefectsFound:
    found = list_defects(world.session, settings=SETTINGS, **kw)
    assert isinstance(found, DefectsFound), found
    return found


def row_of(world, defect):
    return next(r for r in listed(world).defects if r.id == defect.id)


# ---------------------------------------------------------------- SLA and overdue


def test_the_sla_is_the_days_of_the_current_severity_from_the_day_it_was_raised(world):
    made = {s: manual(world, title=f"{s} defect", severity=s).defect for s in ("critical", "high", "medium", "low")}
    created = made["low"].created_at
    rows = {s: row_of(world, d) for s, d in made.items()}
    assert [(s, r.due_at - r.created_at) for s, r in rows.items()] == [
        ("critical", timedelta(days=1)), ("high", timedelta(days=3)), ("medium", timedelta(days=7)), ("low", timedelta(days=14))]
    assert listed(world).sla_days == {"critical": 1, "high": 3, "medium": 7, "low": 14}
    two_days = created + timedelta(days=2, minutes=1)
    over = {r.severity: r.overdue for r in listed(world, now=two_days).defects}
    assert over == {"critical": True, "high": False, "medium": False, "low": False}
    assert row_of(world, made["low"]).age_days == 0
    assert {r.severity: r.age_days for r in listed(world, now=two_days).defects}["low"] == 2


def test_changing_the_severity_changes_the_due_date_and_a_closed_defect_is_never_overdue(world):
    defect = manual(world, severity="low").defect
    later = defect.created_at + timedelta(days=5)
    assert not {r.id: r for r in listed(world, now=later).defects}[defect.id].overdue
    set_defect_severity(world.session, user=MANAGER, defect_id=defect.id, severity="high")
    assert {r.id: r for r in listed(world, now=later).defects}[defect.id].overdue
    step(world, defect, "rejected", note="not a defect")
    assert not {r.id: r for r in listed(world, now=later).defects}[defect.id].overdue


def test_the_settings_are_the_sla(world):
    defect = manual(world, severity="critical").defect
    found = list_defects(world.session, settings=Settings(_env_file=None, defect_sla_days_critical=4), now=defect.created_at)
    assert found.sla_days["critical"] == 4
    assert found.defects[0].due_at - found.defects[0].created_at == timedelta(days=4)


# ---------------------------------------------------------------- filters and counts


def test_filters_by_status_severity_feed_assignee_source_and_age(world):
    a = manual(world, title="a", severity="high").defect
    b = manual(world, title="b", severity="low", feed=False).defect
    c = failing_source(world).defect
    assign_defect(world.session, user=MANAGER, defect_id=a.id, assignee=STEWARD.id, lookup=LOOKUP, notifier=InAppNotifier(world.session))
    step(world, b, "rejected", note="no")

    def ids(**kw):
        found = list_defects(world.session, settings=SETTINGS, **kw)
        return set() if isinstance(found, NoDefects) else {r.id for r in found.defects}

    assert ids() == {a.id, b.id, c.id}
    assert ids(status="assigned") == {a.id} and ids(status="rejected") == {b.id} and ids(status="open") == {c.id}
    assert ids(status="active") == {a.id, c.id}  # every state that is not terminal
    assert ids(severity="high") == {a.id} and ids(severity="low") == {b.id, c.id}  # c: no product, so no impact: low
    assert ids(feed=str(world.feed)) == {a.id, c.id} and ids(feed="syn_exceptions") == {a.id, c.id}
    assert ids(assignee=STEWARD.id) == {a.id}
    assert ids(source="manual") == {a.id, b.id} and ids(source="rule_failure") == {c.id}
    assert ids(age=0) == set() and ids(age=-1) == {a.id, b.id, c.id}
    far = datetime.now(UTC) + timedelta(days=10)
    assert ids(age=5, now=far) == {a.id, b.id, c.id}


def test_the_counts_cover_every_status_and_severity_and_the_overdue(world):
    a = manual(world, severity="critical").defect
    manual(world, severity="low")
    step(world, manual(world, severity="low").defect, "rejected", note="no")
    found = listed(world, now=a.created_at + timedelta(days=2))
    assert set(found.counts.by_status) == {"open", "assigned", "in_progress", "fixed", "verified", "closed", "rejected", "duplicate",
                                           "wont_fix"}
    assert found.counts.by_status["open"] == 2 and found.counts.by_status["rejected"] == 1
    assert found.counts.by_severity == {"critical": 1, "high": 0, "medium": 0, "low": 1}  # the active ones: the rejected one is out
    assert found.counts.overdue == 1
    assert (found.counts.active, found.total) == (2, 3)


def test_the_counts_are_of_every_defect_whatever_the_filters(world):
    manual(world, severity="high")
    step(world, manual(world, severity="low").defect, "rejected", note="no")
    only = listed(world, status="rejected")
    assert only.total == 1
    assert only.counts.by_status["open"] == 1 and only.counts.by_status["rejected"] == 1
    assert only.counts.by_severity == {"critical": 0, "high": 1, "medium": 0, "low": 0}


def test_no_defects_is_a_typed_answer_with_the_counts(world):
    none = list_defects(world.session, settings=SETTINGS)
    assert isinstance(none, NoDefects) and none.reason == "no_defects_raised" and none.counts.active == 0
    manual(world)
    nothing = list_defects(world.session, settings=SETTINGS, severity="critical")
    assert isinstance(nothing, NoDefects) and nothing.reason == "nothing_matches_the_filters" and nothing.counts.active == 1


def test_a_page_is_25_rows_newest_first(world):
    made = [manual(world, title=f"d{n}").defect for n in range(27)]
    first, second = listed(world), listed(world, page=2)
    assert (first.page_size, first.total, len(first.defects), len(second.defects)) == (25, 27, 25, 2)
    assert first.defects[0].id == made[-1].id and second.defects[-1].id == made[0].id


# ---------------------------------------------------------------- the detail


def test_the_detail_has_the_evidence_the_timeline_and_the_moves_open_to_it(world):
    defect = failing_source(world).defect
    assign_defect(world.session, user=MANAGER, defect_id=defect.id, assignee=STEWARD.id, lookup=LOOKUP, notifier=InAppNotifier(world.session))
    comment_defect(world.session, user=STEWARD, defect_id=defect.id, note="Looking at it.")
    found = defect_detail(world.session, defect.id, settings=SETTINGS)
    assert isinstance(found, DefectFound)
    assert found.defect.status == "assigned" and found.description == "It fails."
    assert found.evidence["consecutive_loads"] == 3 and found.evidence["rule_key"] == "r"
    assert [(e.event, e.actor) for e in found.events] == [("raised", BACKEND.id), ("assigned", MANAGER.id), ("status", MANAGER.id),
                                                          ("comment", STEWARD.id)]
    assert found.allowed_moves == ["in_progress", "rejected", "duplicate", "wont_fix"]
    assert found.events[-1].note == "Looking at it." and found.duplicate_of is None


def test_a_duplicate_names_the_defect_it_duplicates_in_the_detail_and_a_link_shows_in_the_timeline(world):
    keep, copy = manual(world, title="keep").defect, manual(world, title="copy").defect
    step(world, copy, "duplicate", duplicate_of=keep.number)
    found = defect_detail(world.session, copy.id, settings=SETTINGS)
    assert found.duplicate_of == keep.number and found.events[-1].related_number == keep.number
    assert found.allowed_moves == []


def test_raising_a_source_again_while_it_is_open_shows_as_a_linked_event(world):
    first = failing_source(world).defect
    raise_defect(world.session, user=OWNER, source_kind="rule_failure", source_ref=f"{world.feed}|r", title="again", description="",
                 notifier=InAppNotifier(world.session), settings=SETTINGS, now=datetime(2026, 11, 6, tzinfo=UTC))
    events = defect_detail(world.session, first.id, settings=SETTINGS).events
    assert [e.event for e in events] == ["raised", "linked"] and events[1].actor == OWNER.id
    assert events[1].detail["evidence"]["consecutive_loads"] == 3


def test_an_unknown_defect_is_a_typed_outcome(world):
    import uuid

    assert isinstance(defect_detail(world.session, uuid.uuid4(), settings=SETTINGS), DefectNotFoundResult)


# ---------------------------------------------------------------- "Next load passed: verify?"


def test_a_fixed_defect_shows_the_next_released_load_that_passes_its_rule(world):
    defect = failing_source(world).defect
    walk(world, defect, "fixed")
    assert row_of(world, defect).next_load_passed is None  # no load since
    loaded_on(world.session, world.feed, world.live.id, soon(1), flags={"r": 3})  # held: 70 of 100, and still failing
    loaded_on(world.session, world.feed, world.live.id, soon(2), flags={"r": 1})  # released (90) but the rule still fails a row
    assert row_of(world, defect).next_load_passed is None
    good = loaded_on(world.session, world.feed, world.live.id, soon(3), flags={})
    later = loaded_on(world.session, world.feed, world.live.id, soon(4), flags={})
    passed = row_of(world, defect).next_load_passed
    assert passed is not None and passed.load_id == good.id and passed.trust_score == 100.0 and later.id != good.id


def test_a_load_from_before_the_defect_was_raised_does_not_count(world):
    defect = failing_source(world).defect
    walk(world, defect, "fixed")
    loaded_on(world.session, world.feed, world.live.id, datetime.now(UTC) - timedelta(days=1), flags={})
    assert row_of(world, defect).next_load_passed is None


@pytest.mark.parametrize("upto", ["assigned", "in_progress", "verified", "closed"])
def test_only_a_fixed_defect_has_the_helper(world, upto):
    defect = failing_source(world).defect
    walk(world, defect, upto)
    loaded_on(world.session, world.feed, world.live.id, soon(2), flags={})
    assert row_of(world, defect).next_load_passed is None


def test_a_defect_with_no_rule_takes_any_released_load_after_it_was_raised(world):
    defect = manual(world).defect
    walk(world, defect, "fixed")
    released = loaded_on(world.session, world.feed, world.live.id, soon(2), flags={"other": 1})
    assert row_of(world, defect).next_load_passed.load_id == released.id


def test_a_defect_with_no_feed_has_no_helper(world):
    defect = manual(world, feed=False).defect
    walk(world, defect, "fixed")
    assert row_of(world, defect).next_load_passed is None


def test_after_a_reopening_only_the_loads_received_after_it_count(world):
    defect = failing_source(world).defect
    raised_at = DefectRepository(world.session).events(defect.id)[0].created_at
    walk(world, defect, "fixed")
    loaded_on(world.session, world.feed, world.live.id, raised_at + timedelta(microseconds=1), flags={})  # after the raise
    assert row_of(world, defect).next_load_passed is not None
    reopen_defect(world.session, user=MANAGER, defect_id=defect.id, notifier=InAppNotifier(world.session))
    for to in ("assigned", "in_progress", "fixed"):  # the assignee is still there
        step(world, defect, to)
    assert row_of(world, defect).next_load_passed is None  # that load was received before the reopening
    after = loaded_on(world.session, world.feed, world.live.id, soon(1), flags={})
    assert row_of(world, defect).next_load_passed.load_id == after.id


# ---------------------------------------------------------------- "Recurred"


def test_a_closed_defect_whose_rule_fails_a_later_load_has_recurred(world):
    defect = failing_source(world).defect
    walk(world, defect, "closed")
    assert row_of(world, defect).recurred is False
    loaded_on(world.session, world.feed, world.live.id, datetime.now(UTC) - timedelta(days=1), flags={"r": 3})  # before the close
    assert row_of(world, defect).recurred is False
    loaded_on(world.session, world.feed, world.live.id, soon(1), flags={"r": 3})
    assert row_of(world, defect).recurred is True


def test_a_later_load_that_does_not_fail_the_rule_is_not_a_recurrence(world):
    defect = failing_source(world).defect
    walk(world, defect, "closed")
    loaded_on(world.session, world.feed, world.live.id, soon(1), flags={"other": 3})
    assert row_of(world, defect).recurred is False


@pytest.mark.parametrize("upto", ["open", "assigned", "fixed", "verified"])
def test_only_a_closed_defect_can_have_recurred(world, upto):
    defect = failing_source(world).defect
    if upto != "open":
        walk(world, defect, upto)
    loaded_on(world.session, world.feed, world.live.id, soon(1), flags={"r": 3})
    assert row_of(world, defect).recurred is False


def test_a_manual_defect_never_recurs(world):
    defect = manual(world, rule_key="r").defect
    walk(world, defect, "closed")
    loaded_on(world.session, world.feed, world.live.id, soon(1), flags={"r": 3})
    assert row_of(world, defect).recurred is False


def test_a_held_load_defect_recurs_when_a_later_load_is_held(world):
    from tests.configured import certified_load

    first = certified_load(world.session, world.feed, "held", received_at=datetime(2026, 11, 3, 8, tzinfo=UTC))
    done = raise_defect(world.session, user=BACKEND, source_kind="held_load", source_ref=str(first.id), title="Held", description="",
                        notifier=InAppNotifier(world.session), settings=SETTINGS)
    walk(world, done.defect, "closed")
    assert row_of(world, done.defect).recurred is False
    certified_load(world.session, world.feed, "released", received_at=soon(1))
    assert row_of(world, done.defect).recurred is False
    certified_load(world.session, world.feed, "held", received_at=soon(2))
    assert row_of(world, done.defect).recurred is True


def test_reopening_a_recurred_defect_makes_it_open_and_no_longer_recurred(world):
    defect = failing_source(world).defect
    walk(world, defect, "closed")
    loaded_on(world.session, world.feed, world.live.id, soon(1), flags={"r": 3})
    assert row_of(world, defect).recurred is True
    reopen_defect(world.session, user=MANAGER, defect_id=defect.id, notifier=InAppNotifier(world.session))
    assert (row_of(world, defect).status, row_of(world, defect).recurred) == ("open", False)


# ---------------------------------------------------------------- open defects by severity (Monitoring, the overview, a feed)


def test_open_defects_are_counted_by_severity_with_the_overdue_and_per_feed(world):
    manual(world, severity="critical")
    manual(world, severity="low", feed=False)
    step(world, manual(world, severity="high").defect, "rejected", note="no")  # terminal: not open
    everything = open_defect_counts(world.session, settings=SETTINGS, now=datetime.now(UTC) + timedelta(days=2))
    assert everything.by_severity == {"critical": 1, "high": 0, "medium": 0, "low": 1} and everything.total == 2
    assert everything.overdue == 1
    one_feed = open_defect_counts(world.session, settings=SETTINGS, feed_id=world.feed)
    assert one_feed.by_severity["critical"] == 1 and one_feed.total == 1
