"""Phase 7.37a, T2: GET and POST /api/amaze/feeds/{id}/master-source. Every backend role reads; the backend team sets; a second
current Bloomberg security master source is 409 naming the feed that is the source."""

from __future__ import annotations

import pytest

from core.repositories.feeds import FeedRepository
from tests.conftest import running_app

pytestmark = pytest.mark.anyio

TEAM = {"X-Dev-User": "dev-backend-team"}
STEWARD = {"X-Dev-User": "dev-data-steward"}
BBG = {"kind": "security_master", "provider": "bloomberg"}


@pytest.fixture
async def client(db_session, migrated_engine):
    async with running_app(engine=migrated_engine, session=db_session) as c:
        yield c


@pytest.fixture
def feeds(db_session):
    repo = FeedRepository(db_session)
    made = [repo.create_candidate(code=f"syn_api_master_{n}", name=f"Api master {n}").id for n in (1, 2)]
    db_session.commit()  # a GET ends its read with a rollback; the feeds must outlive it
    return made


async def test_the_backend_team_marks_and_every_backend_role_reads(client, feeds):
    url = f"/api/amaze/feeds/{feeds[0]}/master-source"
    empty = (await client.get(url, headers=STEWARD)).json()
    assert (empty["outcome"], empty["current"], empty["versions"]) == ("master_source_shown", None, [])
    assert (await client.post(url, json=BBG, headers=STEWARD)).status_code == 403
    saved = await client.post(url, json=BBG, headers=TEAM)
    assert saved.status_code == 200, saved.text
    assert saved.json()["outcome"] == "master_source_saved" and saved.json()["version"]["version"] == 1
    same = await client.post(url, json=BBG, headers=TEAM)
    assert same.json()["outcome"] == "master_source_unchanged"
    shown = (await client.get(url, headers=STEWARD)).json()
    assert (shown["current"]["kind"], shown["current"]["provider"]) == ("security_master", "bloomberg")


async def test_a_second_source_is_409_by_name_and_a_half_setting_is_422(client, feeds):
    assert (await client.post(f"/api/amaze/feeds/{feeds[0]}/master-source", json=BBG, headers=TEAM)).status_code == 200
    second = await client.post(f"/api/amaze/feeds/{feeds[1]}/master-source", json=BBG, headers=TEAM)
    assert second.status_code == 409 and "syn_api_master_1" in second.json()["detail"]
    half = await client.post(f"/api/amaze/feeds/{feeds[1]}/master-source", json={"kind": "security_master"}, headers=TEAM)
    assert half.status_code == 422


async def test_an_unknown_feed_is_404(client):
    missing = "00000000-0000-0000-0000-000000000000"
    assert (await client.get(f"/api/amaze/feeds/{missing}/master-source", headers=TEAM)).status_code == 404
