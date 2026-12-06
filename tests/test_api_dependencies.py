"""Phase 7.32a, T1 (plan docs/plans/phase-7.32a.md): GET and POST /api/amaze/feeds/{id}/load-dependencies. Every backend role reads;
the backend team sets them; a cycle, the feed itself or an unregistered feed is 422, named."""

from __future__ import annotations

import pytest

from core.repositories.feeds import FeedRepository
from ports.config import Settings
from tests.conftest import running_app
from tests.onboarded import registered_feed

pytestmark = pytest.mark.anyio

TEAM = {"X-Dev-User": "dev-backend-team"}
STEWARD = {"X-Dev-User": "dev-data-steward"}


@pytest.fixture
async def client(db_session, migrated_engine):
    async with running_app(engine=migrated_engine, settings=Settings(_env_file=None), session=db_session) as c:
        yield c


@pytest.fixture
def feeds(db_session):
    out = []
    for code in ("syn_api_dep_a", "syn_api_dep_b"):
        feed = FeedRepository(db_session).create_candidate(code=code, name=code)
        registered_feed(db_session, feed.id)
        out.append(feed.id)
    db_session.commit()  # a GET ends its read with a rollback; the feeds must outlive it
    return out


async def test_the_backend_team_saves_and_every_backend_role_reads(client, feeds):
    a, b = feeds
    empty = (await client.get(f"/api/amaze/feeds/{b}/load-dependencies", headers=STEWARD)).json()
    assert empty["outcome"] == "dependencies_shown" and empty["current"] is None
    saved = await client.post(f"/api/amaze/feeds/{b}/load-dependencies", json={"depends_on": [str(a)]}, headers=TEAM)
    assert saved.status_code == 200, saved.text
    assert saved.json()["outcome"] == "dependencies_saved" and saved.json()["version"]["version"] == 1
    shown = (await client.get(f"/api/amaze/feeds/{b}/load-dependencies", headers=STEWARD)).json()
    assert [d["code"] for d in shown["current"]["depends_on"]] == ["syn_api_dep_a"]
    assert [d["code"] for d in (await client.get(f"/api/amaze/feeds/{a}/load-dependencies", headers=STEWARD)).json()["dependents"]] \
        == ["syn_api_dep_b"]


async def test_another_role_may_not_save_and_a_cycle_is_422(client, feeds):
    a, b = feeds
    assert (await client.post(f"/api/amaze/feeds/{b}/load-dependencies", json={"depends_on": [str(a)]},
                              headers=STEWARD)).status_code == 403
    assert (await client.post(f"/api/amaze/feeds/{b}/load-dependencies", json={"depends_on": [str(a)]}, headers=TEAM)).status_code == 200
    cycle = await client.post(f"/api/amaze/feeds/{a}/load-dependencies", json={"depends_on": [str(b)]}, headers=TEAM)
    assert cycle.status_code == 422 and "cycle" in cycle.json()["detail"]
    self_ = await client.post(f"/api/amaze/feeds/{a}/load-dependencies", json={"depends_on": [str(a)]}, headers=TEAM)
    assert self_.status_code == 422 and "itself" in self_.json()["detail"]
