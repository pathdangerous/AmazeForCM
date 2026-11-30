"""Phase 7.23: the impact API (apps/api/routers/impact.py). Read only; any backend role."""

import pytest

from ports.config import Settings
from tests.conftest import running_app
from tests.impact_world import RILEY, world  # noqa: F401

pytestmark = pytest.mark.anyio

STEWARD = {"X-Dev-User": "dev-data-steward"}
CONSUMER = {"X-Dev-User": RILEY}
BASE = "/api/amaze"


@pytest.fixture
async def client(world, migrated_engine):  # noqa: F811
    world.session.commit()
    async with running_app(engine=migrated_engine, settings=Settings(_env_file=None), session=world.session) as c:
        yield c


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


async def test_a_consumer_without_a_backend_role_is_refused(client):
    response = await client.get(f"{BASE}/glossary/elements/volume/dependencies", headers=CONSUMER)
    assert response.status_code == 403
