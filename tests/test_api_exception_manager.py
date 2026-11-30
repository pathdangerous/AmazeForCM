"""Phase 7.24 T1: GET /api/amaze/exceptions (plan docs/plans/phase-7.24.md). Read only: no commit-visibility test (assumption 28).
The actions of the page are the feed page's endpoints; one test here shows the approver rules still hold through them."""

from __future__ import annotations

import pytest

from ports.config import Settings
from tests.conftest import running_app
from tests.test_api_exceptions import held_and_committed
from tests.test_exception_fixes import NEGATIVE_RULE
from tests.test_exceptions_view import world  # noqa: F401 (world is a fixture)

pytestmark = pytest.mark.anyio
STEWARD, OWNER, REQUESTER = ({"X-Dev-User": u} for u in ("dev-exceptions", "dev-data-owner", "dev-requester"))  # 7.26: STEWARD is the exception manager


@pytest.fixture
async def client(db_session, migrated_engine):
    async with running_app(engine=migrated_engine, session=db_session, settings=Settings(_env_file=None)) as c:
        yield c


async def test_the_list_is_open_to_a_backend_role_and_not_to_a_requester(world, client):
    held = held_and_committed(world)
    assert (await client.get("/api/amaze/exceptions", headers=REQUESTER)).status_code == 403
    response = await client.get("/api/amaze/exceptions", headers=OWNER)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["outcome"] == "exceptions_found" and body["page"] == 1 and body["total"] == 3
    group = next(g for g in body["groups"] if g["rule_key"] == NEGATIVE_RULE)
    assert group["load_id"] == str(held.id) and group["feed_code"] == "syn_exceptions" and group["status"] == "open"
    assert group["rows_flagged"] == 1 and group["age_days"] == 0 and group["next_role"] == "exception_manager"
    assert group["samples"] and group["fix"] is None and group["decisions"] == [] and group["consumers"] == 0
    assert body["counts"]["by_status"]["open"] == 3 and body["counts"]["by_feed"][0]["feed_code"] == "syn_exceptions"


async def test_the_filters_and_the_typed_answers(world, client):
    held_and_committed(world)
    only = await client.get("/api/amaze/exceptions", headers=STEWARD, params={"rule": NEGATIVE_RULE, "page": 1})
    assert only.json()["total"] == 1
    older = await client.get("/api/amaze/exceptions", headers=STEWARD, params={"age": 0})  # more than 0 days: none
    assert older.json() == {**older.json(), "outcome": "no_exceptions", "reason": "nothing_matches_the_filters"}
    load = (await client.get("/api/amaze/exceptions", headers=STEWARD)).json()["counts"]["by_load"]
    assert len(load) == 1 and load[0]["groups"] == 3 and load[0]["feed_code"] == "syn_exceptions" and load[0]["version"] >= 1
    by_load = await client.get("/api/amaze/exceptions", headers=STEWARD, params={"load": load[0]["load_id"]})
    assert by_load.json()["total"] == 3
    other = await client.get("/api/amaze/exceptions", headers=STEWARD, params={"load": "00000000-0000-4000-8000-000000000000"})
    assert other.json()["reason"] == "nothing_matches_the_filters"
    unknown = await client.get("/api/amaze/exceptions", headers=STEWARD, params={"feed": "no_such_feed"})
    assert unknown.status_code == 200 and unknown.json() == {"outcome": "feed_not_found", "feed": "no_such_feed"}
    assert (await client.get("/api/amaze/exceptions", headers=STEWARD, params={"status": "bogus"})).status_code == 422
    assert (await client.get("/api/amaze/exceptions", headers=STEWARD, params={"page": 0})).status_code == 422


async def test_an_owner_step_cannot_be_skipped_through_the_pages_own_endpoints(world, client):
    held = held_and_committed(world)
    await client.post(f"/api/amaze/loads/{held.id}/exceptions/propose", headers=STEWARD)
    groups = (await client.get("/api/amaze/exceptions", headers=STEWARD)).json()["groups"]
    waive = next(g for g in groups if g["rule_key"] == NEGATIVE_RULE)
    assert (waive["status"], waive["next_role"]) == ("fix_proposed", "exception_manager")
    decide = f"/api/amaze/loads/{held.id}/exceptions/decision"
    first = await client.post(decide, headers=STEWARD, json={"group_keys": [waive["group_key"]], "decision": "approved"})
    assert first.status_code == 200, first.text
    again = next(g for g in (await client.get("/api/amaze/exceptions", headers=STEWARD)).json()["groups"]
                 if g["rule_key"] == NEGATIVE_RULE)
    assert (again["status"], again["next_role"], again["next_person"]) == ("waiting_owner", "data_owner", "dev-data-owner")
    assert [d["decision"] for d in again["decisions"]] == ["approved"]
    second = await client.post(decide, headers=STEWARD, json={"group_keys": [waive["group_key"]], "decision": "approved"})
    assert second.status_code >= 400  # the steward may not take the owner's step
    still = next(g for g in (await client.get("/api/amaze/exceptions", headers=STEWARD)).json()["groups"]
                 if g["rule_key"] == NEGATIVE_RULE)
    assert still["status"] == "waiting_owner" and len(still["decisions"]) == 1
    done = await client.post(decide, headers=OWNER, json={"group_keys": [waive["group_key"]], "decision": "approved"})
    assert done.status_code == 200
    closed = await client.get("/api/amaze/exceptions", headers=STEWARD, params={"status": "resolved"})
    assert NEGATIVE_RULE in {g["rule_key"] for g in closed.json()["groups"]}
