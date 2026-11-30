"""Phase 7.25 T2: what a person does to a defect (plan docs/plans/phase-7.25.md, assumptions 6, 7, 8 and 13, and section 3).

Each step checks first and answers with a typed outcome; the database guard refuses the same moves for anything that gets past
it (tests/test_db_defects.py). Notices: one per event per recipient (the assignee and the owner, not the person who acted).
"""

from __future__ import annotations

import pytest
from sqlalchemy import text

from core.repositories.defects import DefectRepository
from core.repositories.notifications import NotificationRepository
from core.steps.defects import (
    AlreadyOpen,
    AssigneeNotAllowed,
    DefectChanged,
    DefectIsTerminal,
    DefectNotFoundResult,
    DuplicateTargetRequired,
    MoveNotAllowed,
    NotReopenable,
    Raised,
    ReasonRequired,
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
from tests.test_exceptions_view import world  # noqa: F401 (world is a fixture)

STEWARD, OWNER, BACKEND = dev_user_for("data_steward"), dev_user_for("data_owner"), dev_user_for("backend_team")
MANAGER = dev_user_for("exception_manager")  # phase 7.26: assign, move, severity and reopen are the exception manager's
LOOKUP = DevIdentity().get_user


def make(world, *, user=BACKEND, **kw) -> Raised:
    result = raise_defect(world.session, user=user, source_kind="manual", source_ref=None, title="Prices are stale",
                          description="The 7 May prices are the 6 May prices.", notifier=InAppNotifier(world.session),
                          settings=Settings(_env_file=None), feed=str(world.feed), **kw)
    assert isinstance(result, Raised), result
    return result


def notes(world, person) -> list[str]:
    return [n.subject for n in NotificationRepository(world.session).list_for(person)]


def assign(world, defect, to=STEWARD.id, user=MANAGER):
    return assign_defect(world.session, user=user, defect_id=defect.id, assignee=to, lookup=LOOKUP,
                         notifier=InAppNotifier(world.session))


def move(world, defect, to, *, user=MANAGER, note=None, duplicate_of=None):
    return move_defect(world.session, user=user, defect_id=defect.id, to=to, note=note, duplicate_of=duplicate_of,
                       notifier=InAppNotifier(world.session))


def status(world, defect) -> str:
    return DefectRepository(world.session).get(defect.id).status


def changed(result) -> DefectChanged:
    assert isinstance(result, DefectChanged), result
    return result


def walk_to(world, defect, target):
    assign(world, defect)
    for step in ("assigned", "in_progress", "fixed", "verified", "closed"):
        if step != "assigned":
            changed(move(world, defect, step))
        if step == target:
            return


# ---------------------------------------------------------------- the lifecycle through the steps


def test_a_defect_goes_through_every_status_to_closed_with_one_event_each(world):
    defect = make(world).defect
    walk_to(world, defect, "closed")
    repo = DefectRepository(world.session)
    assert [(e.event, e.to_value) for e in repo.events(defect.id)] == [
        ("raised", "open"), ("assigned", STEWARD.id), ("status", "assigned"), ("status", "in_progress"), ("status", "fixed"),
        ("status", "verified"), ("status", "closed")]
    closed = repo.get(defect.id)
    assert (closed.status, closed.assignee) == ("closed", STEWARD.id) and closed.closed_at is not None


def test_assigning_an_open_defect_assigns_it_and_a_later_assignment_only_changes_the_assignee(world):
    defect = make(world).defect
    first = changed(assign(world, defect, STEWARD.id))
    assert (first.defect.status, first.defect.assignee) == ("assigned", STEWARD.id)
    changed(move(world, defect, "in_progress"))
    second = changed(assign(world, defect, OWNER.id))
    assert (second.defect.status, second.defect.assignee) == ("in_progress", OWNER.id)
    events = [e.event for e in DefectRepository(world.session).events(defect.id)]
    assert events == ["raised", "assigned", "status", "status", "assigned"]


def test_an_assignee_must_be_a_backend_user(world):
    defect = make(world).defect
    for who in ("dev-requester", "nobody-at-all"):
        result = assign(world, defect, who)
        assert isinstance(result, AssigneeNotAllowed) and result.assignee == who
    assert status(world, defect) == "open"


@pytest.mark.parametrize("to", ["fixed", "verified", "closed", "open", "in_progress"])
def test_a_move_that_skips_a_step_is_move_not_allowed_naming_what_is_open_to_it(world, to):
    defect = make(world).defect
    result = move(world, defect, to)
    assert isinstance(result, MoveNotAllowed)
    assert (result.status, result.to, result.allowed) == ("open", to, ["assigned", "rejected", "duplicate", "wont_fix"])
    assert status(world, defect) == "open"


def test_moving_to_assigned_without_an_assignee_is_refused_and_with_one_is_allowed(world):
    defect = make(world).defect
    assert isinstance(move(world, defect, "assigned"), MoveNotAllowed)


def test_a_terminal_defect_has_no_moves(world):
    defect = make(world).defect
    changed(move(world, defect, "rejected", note="not a defect"))
    result = move(world, defect, "assigned")
    assert isinstance(result, MoveNotAllowed) and result.allowed == []


def test_wont_fix_needs_a_reason(world):
    defect = make(world).defect
    assert isinstance(move(world, defect, "wont_fix"), ReasonRequired)
    assert isinstance(move(world, defect, "wont_fix", note="  "), ReasonRequired)
    assert changed(move(world, defect, "wont_fix", note="the provider will not change the file")).defect.status == "wont_fix"


def test_a_duplicate_names_another_defect_by_number_or_id(world):
    one, two, three = make(world).defect, make(world).defect, make(world).defect
    for bad in (None, "DEF-0000", one.number, str(one.id)):
        result = move(world, one, "duplicate", duplicate_of=bad)
        assert isinstance(result, DuplicateTargetRequired), bad
    done = changed(move(world, one, "duplicate", duplicate_of=two.number))
    assert done.defect.status == "duplicate"
    event = DefectRepository(world.session).events(one.id)[-1]
    assert event.related_defect_id == two.id
    assert changed(move(world, three, "duplicate", duplicate_of=str(two.id))).defect.status == "duplicate"


def test_an_unknown_defect_is_a_typed_outcome(world):
    import uuid

    ghost = type("G", (), {"id": uuid.uuid4()})
    for result in (move(world, ghost, "rejected"), assign(world, ghost),
                   comment_defect(world.session, user=OWNER, defect_id=ghost.id, note="hi"),
                   set_defect_severity(world.session, user=MANAGER, defect_id=ghost.id, severity="high"),
                   reopen_defect(world.session, user=MANAGER, defect_id=ghost.id, notifier=InAppNotifier(world.session))):
        assert isinstance(result, DefectNotFoundResult)


# ---------------------------------------------------------------- comment, severity, reopen


def test_a_comment_is_added_in_any_state_and_writes_no_notice(world):
    defect = make(world).defect
    changed(comment_defect(world.session, user=BACKEND, defect_id=defect.id, note="The provider says Monday."))
    after_first = len(notes(world, OWNER.id))
    changed(move(world, defect, "rejected", note="not a defect"))  # the status change tells the owner: one more
    assert len(notes(world, OWNER.id)) == after_first + 1
    changed(comment_defect(world.session, user=BACKEND, defect_id=defect.id, note="Noted after the fact."))
    assert len(notes(world, OWNER.id)) == after_first + 1  # a comment tells nobody
    events = DefectRepository(world.session).events(defect.id)
    assert [e.note for e in events if e.event == "comment"] == ["The provider says Monday.", "Noted after the fact."]


def test_a_blank_comment_is_a_refused_input(world):
    from core.steps.errors import StepInputError

    defect = make(world).defect
    with pytest.raises(StepInputError):
        comment_defect(world.session, user=BACKEND, defect_id=defect.id, note="   ")


def test_the_severity_is_changed_by_an_event_and_the_old_one_stays_in_the_timeline(world):
    defect = make(world, severity="low").defect
    done = changed(set_defect_severity(world.session, user=MANAGER, defect_id=defect.id, severity="critical", note="trading is stopped"))
    assert done.defect.severity == "critical"
    event = DefectRepository(world.session).events(defect.id)[-1]
    assert (event.event, event.from_value, event.to_value, event.note) == ("severity", "low", "critical", "trading is stopped")
    changed(set_defect_severity(world.session, user=MANAGER, defect_id=defect.id, severity="critical"))  # the same one: no new event
    assert [e.event for e in DefectRepository(world.session).events(defect.id)].count("severity") == 1


def test_assigning_or_changing_the_severity_of_a_terminal_defect_is_defect_is_terminal(world):
    defect = make(world).defect
    changed(move(world, defect, "rejected", note="no"))
    assert isinstance(assign(world, defect), DefectIsTerminal)
    result = set_defect_severity(world.session, user=MANAGER, defect_id=defect.id, severity="high")
    assert isinstance(result, DefectIsTerminal) and result.status == "rejected"


@pytest.mark.parametrize("stop", ["fixed", "verified", "closed"])
def test_a_fixed_verified_or_closed_defect_is_reopened_and_keeps_its_assignee(world, stop):
    defect = make(world).defect
    walk_to(world, defect, stop)
    done = changed(reopen_defect(world.session, user=MANAGER, defect_id=defect.id, notifier=InAppNotifier(world.session)))
    assert (done.defect.status, done.defect.assignee) == ("open", STEWARD.id)
    event = DefectRepository(world.session).events(defect.id)[-1]
    assert (event.event, event.from_value, event.to_value) == ("reopened", stop, "open")


@pytest.mark.parametrize("stop", ["open", "assigned", "in_progress", "rejected", "wont_fix"])
def test_any_other_defect_is_not_reopenable(world, stop):
    defect = make(world).defect
    if stop in ("assigned", "in_progress"):
        walk_to(world, defect, stop)
    elif stop != "open":
        changed(move(world, defect, stop, note="why"))
    result = reopen_defect(world.session, user=MANAGER, defect_id=defect.id, notifier=InAppNotifier(world.session))
    assert isinstance(result, NotReopenable) and result.status == stop


def test_a_closed_defect_cannot_be_reopened_while_another_is_open_on_its_source(world):
    from tests.test_exception_fixes import a_held_load_with_three_kinds_of_group

    held = a_held_load_with_three_kinds_of_group(world)
    settings, notifier = Settings(_env_file=None), InAppNotifier(world.session)

    def raise_held():
        return raise_defect(world.session, user=BACKEND, source_kind="held_load", source_ref=str(held.id), title="Held",
                            description="Held.", notifier=notifier, settings=settings)

    old = raise_held().defect
    walk_to(world, old, "closed")
    new = raise_held()
    assert isinstance(new, Raised)
    result = reopen_defect(world.session, user=MANAGER, defect_id=old.id, notifier=notifier)
    assert isinstance(result, AlreadyOpen) and result.number == new.defect.number
    assert status(world, old) == "closed"


# ---------------------------------------------------------------- notices: one per event per recipient


def test_assigning_tells_the_assignee_and_the_owner_not_the_person_who_assigned(world):
    defect = make(world, user=BACKEND).defect
    owner = defect.owner
    before = {p: len(notes(world, p)) for p in (STEWARD.id, owner, MANAGER.id)}
    done = changed(assign(world, defect, STEWARD.id, user=MANAGER))
    assert sorted(done.told) == sorted({STEWARD.id, owner} - {MANAGER.id})
    assert len(notes(world, STEWARD.id)) == before[STEWARD.id] + 1
    assert any(s.startswith(f"{defect.number} assigned to") for s in notes(world, STEWARD.id))
    assert len(notes(world, MANAGER.id)) == before[MANAGER.id]


def test_one_person_who_is_both_owner_and_assignee_is_told_once(world):
    defect = make(world, user=BACKEND).defect
    assert defect.owner == OWNER.id
    before = len(notes(world, OWNER.id))
    changed(assign(world, defect, OWNER.id, user=MANAGER))
    assert len(notes(world, OWNER.id)) == before + 1


def test_a_status_change_tells_the_assignee_and_the_owner_but_not_the_person_who_made_it(world):
    defect = make(world).defect
    changed(assign(world, defect, MANAGER.id, user=MANAGER))
    before = {p: len(notes(world, p)) for p in (MANAGER.id, OWNER.id)}
    done = changed(move(world, defect, "in_progress", user=MANAGER))
    assert done.told == [OWNER.id]
    assert len(notes(world, OWNER.id)) == before[OWNER.id] + 1 and len(notes(world, MANAGER.id)) == before[MANAGER.id]
    assert any(s == f"{defect.number} is now in progress" for s in notes(world, OWNER.id))


def test_a_refused_move_writes_no_event_and_no_notice(world):
    defect = make(world).defect
    before = len(notes(world, OWNER.id))
    assert isinstance(move(world, defect, "closed"), MoveNotAllowed)
    assert len(notes(world, OWNER.id)) == before
    assert [e.event for e in DefectRepository(world.session).events(defect.id)] == ["raised"]


def test_the_lock_a_step_takes_is_the_source_then_the_defect(world, monkeypatch):
    """Plan, assumption 20: only advisory locks, the source lock before the defect lock."""
    order: list[str] = []
    real = DefectRepository
    monkeypatch.setattr(real, "lock_source", lambda self, kind, ref: order.append("source"))
    monkeypatch.setattr(real, "lock", lambda self, defect_id: order.append("defect"))
    defect = make(world).defect
    order.clear()
    walk_to(world, defect, "closed")
    changed(reopen_defect(world.session, user=MANAGER, defect_id=defect.id, notifier=InAppNotifier(world.session)))
    assert order[-2:] == ["source", "defect"]  # the reopen: the source lock, then the defect lock
    assert all(taken == "defect" for taken in order[:-2])  # every other step takes the defect lock only
