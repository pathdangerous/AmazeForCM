"""Phase 7.26 T1: the three personas (plan docs/plans/phase-7.26.md, assumptions 1 to 13, sections 3 and 4).

Operator (Olive: onboarding roles, no operations), Exceptions (Eden: exception_manager, operations), User (Riley). Exception
fixes, reruns and the assign / status / severity / reopen of a defect need exception_manager; raising a defect and commenting stay
open to every backend role. A waiver is exception manager, then the feed's registered owner (supersedes phase 7.14's steward).
"""

from __future__ import annotations

import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError

from core.repositories.errors import NotAnApprover
from core.repositories.proposals import ProposalRepository
from core.repositories.tables import ExceptionResolutionRow
from core.steps.defects import (
    DefectChanged,
    NotExceptionManager,
    Raised,
    assign_defect,
    comment_defect,
    move_defect,
    raise_defect,
    reopen_defect,
    set_defect_severity,
)
from core.steps.exceptions import add_manual_fix, decide_exception_fix, start_rerun
from core.steps.s10_transform import decide_transformation
from ports.config import Settings
from ports.identity.base import ROLES
from ports.identity.dev import DevIdentity
from ports.notify.inapp import InAppNotifier
from tests.conftest import dev_user_for
from tests.test_exception_fixes import (  # noqa: F401 (agent is a fixture)
    NEGATIVE_RULE,
    VOLUME_RULE,
    a_held_load_with_three_kinds_of_group,
    agent,
    by_rule,
    fixes,
)
from tests.test_exceptions_view import world  # noqa: F401 (world is a fixture)

IDENTITY = DevIdentity()
EDEN = IDENTITY.get_user("dev-exceptions")
OLIVE = IDENTITY.get_user("dev-operator")
STEWARD, OWNER, BACKEND = dev_user_for("data_steward"), dev_user_for("data_owner"), dev_user_for("backend_team")


# ---------------------------------------------------------------- the people


def test_eden_is_a_backend_exceptions_persona():
    assert "exception_manager" in ROLES
    assert EDEN is not None and EDEN.display_name == "Eden Exceptions"
    assert (EDEN.roles, EDEN.app) == (["exception_manager", "operations"], "backend")


def test_olive_onboards_and_does_not_hold_operations_or_exception_manager():
    assert set(OLIVE.roles) == {"backend_team", "data_owner", "data_steward", "checker", "glossary_owner"}


def test_sam_steward_and_the_other_single_role_users_do_not_hold_exception_manager():
    holders = [u.id for u in IDENTITY.list_users() if "exception_manager" in u.roles]
    assert holders == ["dev-exceptions"]
    assert [u.id for u in IDENTITY.list_users() if "operations" in u.roles] == ["dev-operations", "dev-exceptions"]


# ---------------------------------------------------------------- the database (0043)


FIX = ('{"load_id": "l", "rule_key": "r", "element_keys": ["volume"], "pattern": "9", "group_key": "g", '
       '"action": "%s", "reason": "because"}')


def _insert_fix(world, roles: str, action: str):
    world.session.execute(text(
        "INSERT INTO proposals (id, kind, feed_id, payload, status, autonomy, origin, author, required_approver_roles) "
        "VALUES (gen_random_uuid(), 'exception_fix', :feed, CAST(:payload AS jsonb), 'pending', 'A1', 'manual', 'dev-x', "
        f"ARRAY[{roles}]::text[])"), {"feed": world.feed, "payload": FIX % action})


@pytest.mark.parametrize("roles, action", [("'exception_manager', 'data_owner'", "waive"), ("'exception_manager'", "refer"),
                                          ("'data_steward', 'data_owner'", "waive"), ("'data_steward'", "refer")])
def test_the_database_accepts_the_new_and_the_old_exception_fix_approvers(world, roles, action):
    with world.session.begin_nested():
        _insert_fix(world, roles, action)


@pytest.mark.parametrize("roles, action", [("'exception_manager'", "waive"), ("'data_owner', 'exception_manager'", "waive"),
                                          ("'exception_manager', 'data_owner'", "refer")])
def test_the_database_refuses_an_exception_fix_with_the_wrong_approvers(world, roles, action):
    with pytest.raises(IntegrityError), world.session.begin_nested():
        _insert_fix(world, roles, action)


# ---------------------------------------------------------------- the fixes the agent proposes


def test_the_agent_gives_a_waiver_exception_manager_then_owner_and_the_rest_exception_manager(world, agent):
    held = a_held_load_with_three_kinds_of_group(world)
    found = fixes(world, agent, held)
    assert agent.approver_roles == ("exception_manager", "data_owner")
    assert found["refer"].required_approver_roles == ["exception_manager"]
    assert found["waive"].required_approver_roles == ["exception_manager", "data_owner"]
    assert found["transformation"].required_approver_roles == ["exception_manager"]


def test_a_data_steward_cannot_decide_an_exception_fix_and_the_exception_manager_can(world, agent):
    refer = fixes(world, agent, a_held_load_with_three_kinds_of_group(world))["refer"]
    with pytest.raises(NotAnApprover):
        decide_exception_fix(world.session, proposal_id=refer.id, user=STEWARD, decision="approved")
    with pytest.raises(NotAnApprover):
        decide_exception_fix(world.session, proposal_id=refer.id, user=OLIVE, decision="approved")
    done = decide_exception_fix(world.session, proposal_id=refer.id, user=EDEN, decision="approved")
    assert done.status == "approved"


def test_a_waiver_is_eden_then_the_registered_owner_and_never_eden_twice(world, agent):
    held = a_held_load_with_three_kinds_of_group(world)
    waive = fixes(world, agent, held)["waive"]
    first = decide_exception_fix(world.session, proposal_id=waive.id, user=EDEN, decision="approved")
    assert (first.status, first.waiting_for) == ("pending", "data_owner")
    assert by_rule(world, held.id)[NEGATIVE_RULE].state == "waiting_for_owner"
    with pytest.raises(NotAnApprover):
        decide_exception_fix(world.session, proposal_id=waive.id, user=EDEN, decision="approved")
    with pytest.raises(NotAnApprover):  # Olive holds data_owner, but is not this feed's registered owner
        decide_exception_fix(world.session, proposal_id=waive.id, user=OLIVE, decision="approved")
    done = decide_exception_fix(world.session, proposal_id=waive.id, user=OWNER, decision="approved")
    assert done.status == "approved"
    assert [r.decided_by for r in world.session.scalars(select(ExceptionResolutionRow))] == ["dev-data-owner"]


def test_an_exception_transformation_is_decided_by_the_exception_manager_not_the_steward(world, agent):
    held = a_held_load_with_three_kinds_of_group(world)
    trim = fixes(world, agent, held)["transformation"]
    with pytest.raises(NotAnApprover):
        decide_transformation(world.session, proposal_id=trim.id, user=STEWARD, decision="approved")
    stored = decide_transformation(world.session, proposal_id=trim.id, user=EDEN, decision="approved")
    assert stored.transformation.source_field == "instr_id"


# ---------------------------------------------------------------- by hand, and the rerun


def test_a_manual_fix_needs_the_exception_manager(world):
    held = a_held_load_with_three_kinds_of_group(world)
    group = by_rule(world, held.id)[VOLUME_RULE].group_key
    for person in (STEWARD, OLIVE):
        with pytest.raises(NotAnApprover):
            add_manual_fix(world.session, load_id=held.id, group_key=group, action="waive", reason="Block trades.",
                           user=person)
    waive = add_manual_fix(world.session, load_id=held.id, group_key=group, action="waive", reason="Block trades.", user=EDEN)
    assert (waive.author, waive.required_approver_roles) == ("dev-exceptions", ["exception_manager", "data_owner"])


def test_a_rerun_needs_the_exception_manager(world):
    held = a_held_load_with_three_kinds_of_group(world)
    with pytest.raises(NotAnApprover):
        start_rerun(world.session, load_id=held.id, reason="Fixed.", user=STEWARD)
    assert start_rerun(world.session, load_id=held.id, reason="Fixed.", user=EDEN).outcome == "nothing_to_rerun"


# ---------------------------------------------------------------- defects: raise and comment open, the rest Eden's


def _raise(world, user):
    return raise_defect(world.session, user=user, source_kind="manual", source_ref=None, title="Prices are stale",
                        description="Same as yesterday.", notifier=InAppNotifier(world.session),
                        settings=Settings(_env_file=None), feed=str(world.feed))


def test_every_backend_role_raises_and_comments_on_a_defect(world):
    raised = _raise(world, OLIVE)
    assert isinstance(raised, Raised)
    assert isinstance(comment_defect(world.session, user=STEWARD, defect_id=raised.defect.id, note="Seen it."), DefectChanged)


def test_assign_move_severity_and_reopen_need_the_exception_manager(world):
    defect = _raise(world, OLIVE).defect
    notifier = InAppNotifier(world.session)
    refused = [
        assign_defect(world.session, user=OLIVE, defect_id=defect.id, assignee=EDEN.id, lookup=IDENTITY.get_user,
                      notifier=notifier),
        move_defect(world.session, user=OLIVE, defect_id=defect.id, to="in_progress", notifier=notifier),
        set_defect_severity(world.session, user=OLIVE, defect_id=defect.id, severity="high"),
        reopen_defect(world.session, user=OLIVE, defect_id=defect.id, notifier=notifier),
    ]
    assert [r.outcome for r in refused] == ["not_exception_manager"] * 4
    assert all(isinstance(r, NotExceptionManager) and r.role == "exception_manager" for r in refused)
    assigned = assign_defect(world.session, user=EDEN, defect_id=defect.id, assignee=EDEN.id, lookup=IDENTITY.get_user,
                             notifier=notifier)
    assert (assigned.outcome, assigned.defect.status) == ("defect_changed", "assigned")
    assert set_defect_severity(world.session, user=EDEN, defect_id=defect.id, severity="high").outcome == "defect_changed"
    assert move_defect(world.session, user=EDEN, defect_id=defect.id, to="in_progress", notifier=notifier).outcome == (
        "defect_changed")
