"""Phase 7.23: the impact API (apps/api/routers/impact.py). Read only; any backend role."""

import pytest

from tests.impact_world import RILEY, client, world  # noqa: F401

pytestmark = pytest.mark.anyio

STEWARD = {"X-Dev-User": "dev-data-steward"}
CONSUMER = {"X-Dev-User": RILEY}
BASE = "/api/amaze"


async def test_a_feeds_dependencies_are_served_with_people_named(world, client):
    response = await client.get(f"{BASE}/feeds/{world.feed.id}/dependencies", headers=STEWARD)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["outcome"] == "feed_dependencies" and body["product"]["code"] == "syn_loadable"
    assert body["product"]["owner_name"] == "Devon Owner"  # the identity port names the owner
    assert {c["user_id"] for c in body["consumers"]} == {"dev-requester", "dev-operator"}
    assert {c["name"] for c in body["consumers"]} == {"Riley Requester", "Olive Operator"}


async def test_an_unknown_feed_is_a_typed_answer(client):
    response = await client.get(f"{BASE}/feeds/00000000-0000-0000-0000-000000000000/dependencies", headers=STEWARD)
    assert response.status_code == 200 and response.json()["outcome"] == "dependency_target_not_found"


async def test_an_elements_dependencies_are_served(world, client):
    response = await client.get(f"{BASE}/glossary/elements/volume/dependencies", headers=STEWARD)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["outcome"] == "element_dependencies"
    assert {f["feed"]["code"] for f in body["feeds"]} == {"syn_loadable", "syn_second"}
    unknown = await client.get(f"{BASE}/glossary/elements/nope/dependencies", headers=STEWARD)
    assert unknown.json()["outcome"] == "dependency_target_not_found"


async def test_a_feeds_lineage_is_served_with_its_people_named(world, client):
    response = await client.get(f"{BASE}/feeds/{world.feed.id}/lineage", headers=STEWARD)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["outcome"] == "feed_lineage" and body["product"]["code"] == "syn_loadable"
    assert {c["source_column"] for c in body["columns"]} == {"instr_id", "trade_date", "traded_qty"}
    assert {c["name"] for c in body["consumers"]} == {"Riley Requester", "Olive Operator"}
    missing = await client.get(f"{BASE}/feeds/00000000-0000-0000-0000-000000000000/lineage", headers=STEWARD)
    assert missing.json()["outcome"] == "dependency_target_not_found"


async def test_the_glossary_usage_is_served_by_element_key(world, client):
    response = await client.get(f"{BASE}/glossary/usage", headers=STEWARD)
    assert response.status_code == 200, response.text
    assert response.json()["volume"] == {"feeds": 2, "product_columns": 2}


async def test_a_consumer_without_a_backend_role_is_refused(client):
    response = await client.get(f"{BASE}/glossary/elements/volume/dependencies", headers=CONSUMER)
    assert response.status_code == 403
    posted = await client.post(f"{BASE}/impact", headers=CONSUMER, json={"changes": [{"kind": "feed_paused"}]})
    assert posted.status_code == 403


async def test_the_impact_of_a_type_change_names_the_column_and_the_people(world, client):
    body = {"feed_id": str(world.feed.id), "changes": [
        {"kind": "column_type_changed", "column": "traded_qty", "was": "BIGINT", "now": "VARCHAR"}]}
    response = await client.post(f"{BASE}/impact", headers=STEWARD, json=body)
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["outcome"] == "impact_found" and result["severity"] == "breaking"
    [item] = result["items"]
    assert item["product_name"] == "Syn loadable" and item["columns"][0]["source_column"] == "traded_qty"
    assert set(item["consumers"]["names"]) == {"Riley Requester", "Olive Operator"} and item["consumers"]["count"] == 2


async def test_an_impact_request_with_no_change_or_an_unknown_kind_is_refused(world, client):
    assert (await client.post(f"{BASE}/impact", headers=STEWARD, json={"changes": []})).status_code == 422
    assert (await client.post(f"{BASE}/impact", headers=STEWARD, json={"changes": [{"kind": "nope"}]})).status_code == 422


async def test_an_impact_with_nothing_to_judge_is_a_typed_answer_not_an_error(world, client):
    body = {"feed_id": str(world.feed.id), "changes": [{"kind": "new_code_version"}]}
    result = (await client.post(f"{BASE}/impact", headers=STEWARD, json=body)).json()
    assert result["outcome"] == "no_impact"
    missing = {"feed_id": "00000000-0000-0000-0000-000000000000", "changes": [{"kind": "feed_paused"}]}
    assert (await client.post(f"{BASE}/impact", headers=STEWARD, json=missing)).json()["outcome"] == "impact_target_not_found"
