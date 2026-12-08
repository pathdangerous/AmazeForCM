"""Phase 7.31, T1 (plan docs/plans/phase-7.31.md, 2.4 to 2.6): GET and POST /api/amaze/feeds/{id}/sla. Every backend role reads;
the backend team or the exception manager sets it; a ladder that does not fit, or names an unknown user, is 422."""

from __future__ import annotations

import pytest

from core.repositories.feeds import FeedRepository
from ports.config import Settings
from tests.conftest import running_app

pytestmark = pytest.mark.anyio

EDEN = {"X-Dev-User": "dev-exceptions"}
TEAM = {"X-Dev-User": "dev-backend-team"}
STEWARD = {"X-Dev-User": "dev-data-steward"}
REQUESTER = {"X-Dev-User": "dev-requester"}
LADDER = {"failed": [{"level": 1, "minutes": 0, "recipients": ["dev-exceptions"]},
                     {"level": 2, "minutes": 1, "recipients": ["dev-operator"]}]}


@pytest.fixture
async def client(db_session, migrated_engine):
    async with running_app(engine=migrated_engine, settings=Settings(_env_file=None), session=db_session) as c:
        yield c


@pytest.fixture
def feed(db_session):
    return FeedRepository(db_session).create_candidate(code="syn_api_sla", name="API SLA").id


async def test_a_feed_without_an_sla_is_sla_not_set(client, feed):
    response = await client.get(f"/api/amaze/feeds/{feed}/sla", headers=STEWARD)
    assert response.status_code == 200 and response.json()["outcome"] == "sla_not_set"
    # the people a level may name: every backend user, never the requester
    users = response.json()["backend_users"]
    assert {"dev-exceptions", "dev-operator", "dev-backend-team"} <= set(users) and "dev-requester" not in users


async def test_the_exception_manager_and_the_backend_team_save_and_every_backend_role_reads(client, feed):
    saved = await client.post(f"/api/amaze/feeds/{feed}/sla", json=LADDER, headers=EDEN)
    assert saved.status_code == 200, saved.text
    assert saved.json()["outcome"] == "sla_saved" and saved.json()["sla"]["version"] == 1
    again = await client.post(f"/api/amaze/feeds/{feed}/sla", json={}, headers=TEAM)
    assert again.json()["sla"]["version"] == 2
    shown = (await client.get(f"/api/amaze/feeds/{feed}/sla", headers=STEWARD)).json()
    assert shown["outcome"] == "sla_shown" and [v["version"] for v in shown["versions"]] == [1, 2]
    assert shown["breaches"] == [] and shown["counts"] == {  # phase 7.39: per catalogue event
        e: 0 for e in ("waiting_for_file", "upstream_delayed", "running_long", "wrong_format", "empty_file",
                       "exceptions_over_tolerance", "load_failed")}
    assert shown["arrived_not_loaded"] is False


async def test_another_role_may_not_save_and_the_requester_may_not_read(client, feed):
    assert (await client.post(f"/api/amaze/feeds/{feed}/sla", json=LADDER, headers=STEWARD)).status_code == 403
    assert (await client.get(f"/api/amaze/feeds/{feed}/sla", headers=REQUESTER)).status_code == 403


@pytest.mark.parametrize("body", [
    {"failed": [{"level": 2, "minutes": 0, "recipients": ["dev-exceptions"]}]},  # a gap
    {"failed": [{"level": 1, "minutes": 0, "recipients": []}]},  # no recipient
    {"failed": [{"level": 1, "minutes": 0, "recipients": ["dev-nobody"]}]},  # an unknown user
    {"failed": [{"level": 1, "minutes": 0, "recipients": ["dev-requester"]}]},  # not a backend user
    {"drift": [{"level": 1, "minutes": 0, "recipients": ["dev-exceptions"]}]},  # not an event
])
async def test_a_bad_ladder_is_422(client, feed, body):
    response = await client.post(f"/api/amaze/feeds/{feed}/sla", json=body, headers=EDEN)
    assert response.status_code == 422, response.text


async def test_an_unknown_feed_is_404(client):
    response = await client.get("/api/amaze/feeds/00000000-0000-0000-0000-000000000000/sla", headers=EDEN)
    assert response.status_code == 404
