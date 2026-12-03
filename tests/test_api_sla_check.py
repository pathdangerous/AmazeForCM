"""Phase 7.31, T3 (plan docs/plans/phase-7.31.md, assumption 19): POST /api/amaze/sla/check, "Check SLAs now". The exception
manager runs the same check as the job, with now = the server time; the answer is typed sla_checked with the counts."""

from __future__ import annotations

import pytest

from core.domain.sla import SlaInput
from core.repositories.sla import SlaRepository
from ports.config import Settings
from tests.configured import certified_load
from tests.conftest import running_app
from tests.test_sla_check import live_feed

pytestmark = pytest.mark.anyio

EDEN = {"X-Dev-User": "dev-exceptions"}


@pytest.fixture
async def client(db_session, migrated_engine):
    async with running_app(engine=migrated_engine, settings=Settings(_env_file=None), session=db_session) as c:
        yield c


async def test_check_slas_now_opens_and_sends_and_says_how_many(client, db_session):
    feed, _ = live_feed(db_session, "syn_api_sla_check")
    SlaRepository(db_session).add_version(feed_id=feed, decided_by="dev-exceptions", sla=SlaInput.model_validate(
        {"failed": [{"level": 1, "minutes": 0, "recipients": ["dev-exceptions"]}]}))
    certified_load(db_session, feed, "held")
    db_session.commit()  # the check ends its read with a rollback, as the job does
    response = await client.post("/api/amaze/sla/check", headers=EDEN)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["outcome"] == "sla_checked" and (body["opened"], body["sent"], body["closed"]) == (1, 1, 0)
    assert body["feeds"] >= 1
    again = (await client.post("/api/amaze/sla/check", headers=EDEN)).json()
    assert (again["opened"], again["sent"]) == (0, 0)  # once each


@pytest.mark.parametrize("user", ["dev-operator", "dev-backend-team", "dev-data-steward"])
async def test_only_the_exception_manager_may_check(client, user):
    assert (await client.post("/api/amaze/sla/check", headers={"X-Dev-User": user})).status_code == 403


async def test_the_requester_may_not_check(client):
    assert (await client.post("/api/amaze/sla/check", headers={"X-Dev-User": "dev-requester"})).status_code == 403
