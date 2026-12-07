"""Phase 7.37b, T3: GET /api/amaze/masters/conflicts and POST /api/amaze/masters/conflicts/{id}/decision. Every backend role
reads; the backend team decides; deciding twice is 409, a choice not offered 422, an unknown conflict 404."""

from __future__ import annotations

import uuid

import pytest

from tests.conftest import running_app
from tests.test_match_conflicts import torn  # noqa: F401 (fixture)
from tests.test_mastering import files, source  # noqa: F401 (fixtures)

pytestmark = pytest.mark.anyio

TEAM, STEWARD, OPERATOR = ({"X-Dev-User": u} for u in ("dev-backend-team", "dev-data-steward", "dev-operator"))


@pytest.fixture
async def client(db_session, migrated_engine):
    async with running_app(engine=migrated_engine, session=db_session) as c:
        yield c


async def test_every_backend_role_lists_and_the_backend_team_decides_once(client, db_session, torn):  # noqa: F811
    conflict, a, b, _ = torn
    db_session.commit()  # a GET ends its read with a rollback; the conflict must outlive it
    for who in (STEWARD, OPERATOR):
        listed = await client.get("/api/amaze/masters/conflicts", params={"status": "open"}, headers=who)
        assert listed.status_code == 200 and listed.json()["open"] == 1
    url = f"/api/amaze/masters/conflicts/{conflict}/decision"
    assert (await client.post(url, json={"decision": "same_as", "internal_id": a}, headers=STEWARD)).status_code == 403
    offered = await client.post(url, json={"decision": "same_as", "internal_id": "AMZ999999"}, headers=TEAM)
    assert offered.status_code == 422 and "not one of" in offered.json()["detail"]
    decided = await client.post(url, json={"decision": "same_as", "internal_id": b}, headers=TEAM)
    assert decided.status_code == 200, decided.text
    assert (decided.json()["outcome"], decided.json()["internal_id"]) == ("conflict_decided", b)
    again = await client.post(url, json={"decision": "new_security"}, headers=TEAM)
    assert again.status_code == 409


async def test_an_unknown_conflict_is_404_and_a_bad_body_422(client):
    url = f"/api/amaze/masters/conflicts/{uuid.uuid4()}/decision"
    assert (await client.post(url, json={"decision": "same_as", "internal_id": "AMZ000001"}, headers=TEAM)).status_code == 404
    assert (await client.post(url, json={"decision": "merge"}, headers=TEAM)).status_code == 422
