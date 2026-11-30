"""Phase 7.23, T4: the approvals that touch a live feed record their impact and tell each consumer once. By the API on the
shared session; the decision endpoints are the ones the workbench and the onboarding use."""

from __future__ import annotations

import pytest
from sqlalchemy import select, text

from core.repositories.feed_profiles import FeedProfileRepository
from core.repositories.loads import LoadRepository
from core.repositories.proposals import ProposalRepository
from core.repositories.tables import ImpactRecordRow
from tests.configured import mapping_proposal
from tests.impact_world import GRANTEE, RILEY, client, world  # noqa: F401
from tests.test_impact_of import upload_row

pytestmark = pytest.mark.anyio

TEAM = {"X-Dev-User": "dev-backend-team"}
STEWARD = {"X-Dev-User": "dev-data-steward"}
GLOSSARY_OWNER = {"X-Dev-User": "dev-glossary-owner"}
OPERATIONS = {"X-Dev-User": "dev-operations"}


def notices(world, recipient=RILEY):
    return [r for r in world.session.execute(text(
        "SELECT subject, body, link FROM notifications WHERE recipient = :r AND subject NOT LIKE 'Ready%' "
        "AND subject NOT LIKE 'Load held%' ORDER BY created_at"), {"r": recipient})]


def records(world):
    return list(world.session.scalars(select(ImpactRecordRow).order_by(ImpactRecordRow.created_at)))


def drift_action(world, action: str, column: str, **params):
    """A drift action as step 12 writes it: a proposal made by code on the feed's latest profile, pending."""
    profile = FeedProfileRepository(world.session).latest(world.feed.id)
    load = LoadRepository(world.session).list_for_feed(world.feed.id)[0]
    payload = {"profile_id": str(profile.id), "action": action, "columns": [column], "params": params, "applied_by": "manual",
               "reason": f"{column}: {action}", "drift": {"load_id": str(load.id)}}
    proposal = ProposalRepository(world.session).create_by_rule(kind="profile_action", payload=payload,
                                                                required_approver_roles=["backend_team"], feed_id=world.feed.id)
    world.session.commit()
    return proposal.id


async def decide(client, proposal_id, headers, decision="approved", **body):
    response = await client.post(f"/api/amaze/proposals/{proposal_id}/decision", headers=headers,
                                 json={"decision": decision, **body})
    assert response.status_code == 200, response.text


async def test_selecting_a_type_change_action_records_it_and_tells_the_consumers_once(world, client):
    action = drift_action(world, "accept_type_change", "traded_qty", **{"from": "BIGINT", "to": "VARCHAR"})
    await decide(client, action, TEAM)
    for person in (RILEY, GRANTEE):
        [(subject, body, link)] = notices(world, person)
        assert subject == "traded_qty in Syn loadable changed type" and link == "#/product/syn_loadable"
        assert "BIGINT to VARCHAR" in body
    [record] = records(world)
    assert (record.kind, record.severity, record.approved_by) == ("column_type_changed", "breaking", "dev-backend-team")
    assert record.change_key == f"column_type_changed:{action}:{world.feed.id}"
    again = await client.post(f"/api/amaze/proposals/{action}/decision", headers=TEAM, json={"decision": "approved"})
    assert again.status_code == 409  # already decided: nothing is written twice
    assert len(records(world)) == 1 and len(notices(world)) == 1


async def test_rejecting_an_action_records_nothing_and_tells_nobody(world, client):
    action = drift_action(world, "accept_type_change", "traded_qty", **{"from": "BIGINT", "to": "VARCHAR"})
    await decide(client, action, TEAM, decision="rejected", note="Not now.")
    assert records(world) == [] and notices(world) == []


async def test_a_new_column_action_is_recorded_as_informational_and_pages_nobody(world, client):
    action = drift_action(world, "map_new_column", "BEST_FCF")
    await decide(client, action, TEAM)
    [record] = records(world)
    assert record.severity == "informational" and notices(world) == []


async def test_an_action_that_touches_no_column_writes_nothing(world, client):
    action = drift_action(world, "review_rule", "traded_qty", rule_key="volume_limit", was="0.0100", now="0.1000")
    await decide(client, action, TEAM)
    assert records(world) == [] and notices(world) == []


async def test_approving_another_element_for_a_mapped_column_tells_the_consumers(world, client):
    proposal = mapping_proposal(world.session, world.feed.id, "traded_qty", ["close_price"])
    world.session.commit()
    await decide(client, proposal.id, STEWARD, choice="close_price")
    [(subject, _, _)] = notices(world)
    assert subject == "traded_qty in Syn loadable will become another column"
    assert [r.severity for r in records(world)] == ["breaking"]


async def test_rejecting_a_mapping_tells_nobody(world, client):
    proposal = mapping_proposal(world.session, world.feed.id, "traded_qty", ["close_price"])
    world.session.commit()
    await decide(client, proposal.id, STEWARD, decision="rejected", note="No.")
    assert records(world) == [] and notices(world) == []


async def test_approving_a_glossary_file_row_that_changes_a_data_type_tells_each_products_consumers(world, client):
    proposal_id = upload_row(world, "volume", data_type="decimal")
    world.session.commit()
    response = await client.post("/api/amaze/glossary/imports/decision", headers=GLOSSARY_OWNER,
                                 json={"proposal_ids": [str(proposal_id)], "decision": "approved"})
    assert response.status_code == 200, response.text
    assert response.json()["items"][0]["outcome"] == "approved"
    [(subject, _, _)] = notices(world)
    assert subject == "traded_qty in Syn loadable: its data type changed in the glossary"
    assert {r.feed_code for r in records(world)} == {"syn_loadable", "syn_second"}


async def test_rejecting_a_glossary_file_row_writes_nothing(world, client):
    proposal_id = upload_row(world, "volume", data_type="decimal")
    world.session.commit()
    response = await client.post("/api/amaze/glossary/imports/decision", headers=GLOSSARY_OWNER,
                                 json={"proposal_ids": [str(proposal_id)], "decision": "rejected", "note": "No."})
    assert response.status_code == 200 and records(world) == [] and notices(world) == []


async def test_changing_a_schedule_to_one_time_tells_the_consumers_and_the_same_schedule_again_does_not(world, client):
    body = {"kind": "one_time"}
    first = await client.post(f"/api/amaze/feeds/{world.feed.id}/schedule", headers=TEAM, json=body)
    assert first.json()["outcome"] == "schedule_set"
    [(subject, _, _)] = notices(world)
    assert subject == "Syn loadable will no longer be refreshed"
    again = await client.post(f"/api/amaze/feeds/{world.feed.id}/schedule", headers=TEAM, json=body)
    assert again.json()["outcome"] == "schedule_unchanged"
    assert len(notices(world)) == 1 and len(records(world)) == 1


async def test_pausing_a_feed_tells_the_consumers(world, client):
    response = await client.post(f"/api/amaze/feeds/{world.feed.id}/pause", headers=OPERATIONS, json={"reason": "The vendor moves."})
    assert response.status_code == 200, response.text
    [(subject, _, _)] = notices(world)
    assert subject == "Syn loadable is paused" and records(world)[0].approved_by == "dev-operations"


async def test_deleting_a_feed_is_recorded_and_keeps_its_own_notice_only(world, client):
    response = await client.request("DELETE", f"/api/amaze/feeds/{world.feed.id}", headers=OPERATIONS,
                                    json={"reason": "The demo is over.", "confirm_code": "syn_loadable"})
    assert response.status_code == 200, response.text
    assert [s for s, _, _ in notices(world)] == ["Feed deleted: syn_loadable"]
    [record] = records(world)
    assert (record.kind, record.severity, record.feed_code) == ("feed_deleted", "breaking", "syn_loadable")
