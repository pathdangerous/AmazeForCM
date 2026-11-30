"""Phase 7.25 T4: GET /api/amaze/defects/suggestions and POST .../suggestions/dismiss (plan docs/plans/phase-7.25.md, assumption 15).
Open to every backend role; a requester is refused. The steps are tested in tests/test_defect_suggestions.py."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from ports.config import Settings
from tests.conftest import running_app
from tests.reporting import loaded_on
from tests.test_exceptions_view import world  # noqa: F401 (world is a fixture)

pytestmark = pytest.mark.anyio
TEAM, STEWARD, REQUESTER = ({"X-Dev-User": u} for u in ("dev-backend-team", "dev-data-steward", "dev-requester"))


@pytest.fixture
async def client(world, migrated_engine):
    for day in (3, 4, 5):  # a rule failing three loads in a row (a feed with no schedule of its own would show nothing else)
        loaded_on(world.session, world.feed, world.live.id, datetime(2026, 11, day, 8, tzinfo=UTC), flags={"r": 3})
    world.session.commit()
    async with running_app(engine=migrated_engine, session=world.session, settings=Settings(_env_file=None)) as c:
        yield c


def rule_failure(body):
    return [s for s in body.get("suggestions", []) if s["source_kind"] == "rule_failure"]


async def test_suggestions_are_listed_with_what_raise_needs(client, world):
    response = await client.get("/api/amaze/defects/suggestions", headers=STEWARD)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["outcome"] == "suggestions_found"
    [s] = rule_failure(body)
    assert s["source_ref"] == f"{world.feed}|r" and s["feed_code"] == "syn_exceptions" and s["rule_key"] == "r"
    assert s["marker"] and s["title"] and "3 loads in a row" in s["reason"]


async def test_a_requester_is_refused(client):
    assert (await client.get("/api/amaze/defects/suggestions", headers=REQUESTER)).status_code == 403
    response = await client.post("/api/amaze/defects/suggestions/dismiss", headers=REQUESTER,
                                 json={"source_kind": "rule_failure", "source_ref": "x"})
    assert response.status_code == 403


async def test_a_dismissal_hides_the_suggestion_and_a_second_one_says_so(client):
    [s] = rule_failure((await client.get("/api/amaze/defects/suggestions", headers=TEAM)).json())
    body = {"source_kind": s["source_kind"], "source_ref": s["source_ref"], "marker": s["marker"], "note": "known"}
    first = await client.post("/api/amaze/defects/suggestions/dismiss", json=body, headers=TEAM)
    assert first.status_code == 200 and first.json() == {"outcome": "suggestion_dismissed", "source_kind": "rule_failure",
                                                         "source_ref": s["source_ref"], "marker": s["marker"]}
    after = (await client.get("/api/amaze/defects/suggestions", headers=TEAM)).json()
    assert rule_failure(after) == []
    again = await client.post("/api/amaze/defects/suggestions/dismiss", json=body, headers=STEWARD)
    assert again.json()["outcome"] == "already_dismissed"


@pytest.mark.parametrize("over", [dict(source_kind="gossip"), dict(source_ref="  "), dict(surprise=1)])
async def test_a_malformed_dismissal_is_422(client, over):
    body = {"source_kind": "rule_failure", "source_ref": "x", **over}
    assert (await client.post("/api/amaze/defects/suggestions/dismiss", json=body, headers=TEAM)).status_code == 422


async def test_a_suggestion_is_raised_through_the_ordinary_endpoint_and_then_disappears(client):
    [s] = rule_failure((await client.get("/api/amaze/defects/suggestions", headers=TEAM)).json())
    raised = await client.post("/api/amaze/defects", headers=TEAM, json={
        "source_kind": s["source_kind"], "source_ref": s["source_ref"], "title": s["title"], "description": s["reason"]})
    assert raised.json()["outcome"] == "raised"
    assert rule_failure((await client.get("/api/amaze/defects/suggestions", headers=TEAM)).json()) == []
