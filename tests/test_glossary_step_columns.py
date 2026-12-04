"""Phase 7.31c (docs/plans/phase-7.31c.md): a column with no glossary match is chosen, drafted and mapped in the Glossary
requests step. Mapping completes without a choice; Glossary requests does not. No model call is added."""

from __future__ import annotations

import pytest

from core.repositories.configuration import MappingRepository
from core.repositories.errors import DecisionNeeded
from core.repositories.proposals import ProposalRepository
from core.steps.onboarding import approve_and_next, decide_cannot_map, edit_item, reject_item
from core.steps.s05_glossary import decide_element
from ports.notify.inapp import InAppNotifier
from tests.test_glossary_requests import REQUESTER, at_mapping, pick
from tests.test_mapping_first import settle_mapping_items
from tests.test_onboarding import OPERATOR, approve, current, view, work


def at_glossary(db_session, tmp_path):
    w = at_mapping(db_session, tmp_path)
    settle_mapping_items(w)
    approve(w)
    work(w)
    assert current(w).current_step == "glossary"
    return w


def choose(w, action, columns):
    decided = decide_cannot_map(w.session, session_id=w.session_id, action=action, columns=columns, user=OPERATOR)
    w.session.commit()
    return decided


def states(w):
    return {c.column: c.state for c in view(w).cannot_map}


def test_mapping_completes_with_every_cannot_map_column_undecided(db_session, glossary, tmp_path):
    w = at_mapping(db_session, tmp_path)
    assert set(states(w).values()) == {"undecided"}
    settle_mapping_items(w)
    assert view(w).can_approve
    approve(w)
    assert current(w).current_step == "glossary"


def test_glossary_requests_waits_for_every_column_and_the_choice_is_made_there(db_session, glossary, tmp_path):
    w = at_glossary(db_session, tmp_path)
    first, second, *rest = states(w)
    choose(w, "hold", rest + [second])
    ws = view(w)
    assert not ws.can_approve and "cannot be mapped" in (ws.blocked_by or "")
    with pytest.raises(DecisionNeeded, match="cannot be mapped"):
        approve_and_next(db_session, session_id=w.session_id, user=OPERATOR, ctx=w.ctx)
    db_session.rollback()

    choose(w, "ignore", [first])
    assert states(w)[first] == "ignored" and view(w).can_approve
    approve(w)
    assert current(w).current_step == "transformations"


def test_a_request_on_the_step_drafts_the_element_there_and_a_rejection_makes_it_undecided(db_session, glossary,
                                                                                           tmp_path):
    w = at_glossary(db_session, tmp_path)
    column = pick(w)[0]
    choose(w, "request", [column])
    assert current(w).step_states["glossary"] == "agent_working"
    work(w)  # the step's own job drafts the element
    [element] = [i for i in view(w).items if i.kind == "glossary_element"]
    assert element.column == column and states(w)[column] == "requested"

    reject_item(db_session, session_id=w.session_id, proposal_id=element.proposal_id, user=OPERATOR,
                note="Not an element.", ctx=w.ctx)
    db_session.commit()
    assert states(w)[column] == "undecided" and not view(w).can_approve


def test_the_element_then_its_mapping_are_decided_from_the_steps_items(db_session, glossary, tmp_path):
    w = at_glossary(db_session, tmp_path)
    column, *rest = states(w)
    choose(w, "hold", rest)
    choose(w, "request", [column])
    work(w)
    [element] = view(w).items
    # approved without the onboarding's own route (the main Glossary page): the mapping still shows in the step
    decide_element(db_session, proposal_id=element.proposal_id, user=OPERATOR, decision="approved", choice=None,
                   note=None, notifier=InAppNotifier(db_session), stewards=[])
    db_session.commit()
    [mapping] = [i for i in view(w).items if i.kind == "mapping"]
    assert (mapping.column, mapping.status, mapping.needs_decision) == (column, "pending", True)
    assert ProposalRepository(db_session).get(mapping.proposal_id).required_approver_roles == ["data_steward"]

    edited = edit_item(db_session, session_id=w.session_id, proposal_id=mapping.proposal_id, user=OPERATOR,
                       payload={**mapping.payload, "reason": "Checked by the steward."})
    db_session.commit()
    assert [i.proposal_id for i in view(w).items if i.kind == "mapping"] == [edited.id]

    approve(w)  # Approve & next decides the mapping
    assert current(w).current_step == "transformations"
    assert column in {m.source_field for m in MappingRepository(db_session).current_for_feed(w.feed_id)}


def test_the_mapping_step_does_not_list_a_requested_columns_proposal(db_session, glossary, tmp_path):
    w = at_glossary(db_session, tmp_path)
    column, *rest = states(w)
    choose(w, "hold", rest)
    choose(w, "request", [column])
    work(w)
    approve(w)
    from core.steps.onboarding import workspace

    seen = workspace(db_session, session_id=w.session_id, settings=w.settings, step="mapping")
    assert column not in {i.column for i in seen.items}
    assert REQUESTER  # the four-eyes and role rules are tested in tests/test_glossary_requests.py


@pytest.mark.anyio
async def test_the_route_takes_a_choice_on_the_glossary_step_and_wakes_the_onboarding_worker(own_schema, tmp_path):  # noqa: F811
    async with Real(own_schema, tmp_path).app() as r:
        oid = (await upload_and_confirm(r.client))["onboarding_id"]
        r.worker.drain()  # the profile
        await r.call("POST", f"/{oid}/approve", json={})
        r.worker.drain()  # the mapping
        shown = await r.call("GET", f"/{oid}")
        for item in [i for i in shown["items"] if i["needs_decision"]]:
            await r.call("POST", f"/{oid}/items/{item['proposal_id']}/decision", json={
                "decision": "approved", "choice": item["payload"].get("recommended") or item["payload"]["candidates"][0]})
        await r.call("POST", f"/{oid}/approve", json={})  # no choice needed on Mapping
        r.worker.drain()  # the glossary step: nothing requested yet
        column = (await r.call("GET", f"/{oid}"))["cannot_map"][0]["column"]
        await r.call("POST", f"/{oid}/cannot-map", json={"action": "request", "columns": [column]})
        r.worker.drain()
        after = await r.call("GET", f"/{oid}")
        assert [i["column"] for i in after["items"] if i["kind"] == "glossary_element"] == [column]


from tests.test_api_onboarding import Real, upload_and_confirm  # noqa: E402
from tests.test_commit_visibility import own_schema  # noqa: E402, F401 (fixture)
