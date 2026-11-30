"""Phase 7.24 T3: GET /api/amaze/monitoring?date= (plan docs/plans/phase-7.24.md). Read only: no commit-visibility test
(assumption 28). Statuses that depend on the time of day are tested in tests/test_monitoring.py with a fixed clock; here the
feeds are the ones whose answer is the same at any hour (no schedule, a one-time load, a load held yesterday)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from ports.config import Settings
from tests.conftest import running_app
from tests.test_monitoring import DAILY, ONE_TIME, feed_with

pytestmark = pytest.mark.anyio
TEAM, STEWARD, REQUESTER = ({"X-Dev-User": u} for u in ("dev-backend-team", "dev-data-steward", "dev-requester"))


@pytest.fixture
async def client(db_session, migrated_engine):
    async with running_app(engine=migrated_engine, session=db_session, settings=Settings(_env_file=None)) as c:
        yield c


def yesterday() -> datetime:
    return (datetime.now(UTC) - timedelta(days=1)).replace(hour=6, minute=45, second=0, microsecond=0)


async def test_no_registered_feed_is_a_typed_answer(client):
    response = await client.get("/api/amaze/monitoring", headers=TEAM)
    assert response.status_code == 200 and response.json() == {"outcome": "no_registered_feeds"}


async def test_the_rows_are_open_to_a_backend_role_and_not_to_a_requester(client, db_session):
    feed_with(db_session, "syn_no_schedule", None, [(yesterday(), "released")])
    feed_with(db_session, "syn_once", ONE_TIME, [(yesterday(), "released")])
    db_session.commit()
    assert (await client.get("/api/amaze/monitoring", headers=REQUESTER)).status_code == 403
    response = await client.get("/api/amaze/monitoring", headers=STEWARD)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["outcome"] == "monitoring_shown" and body["is_today"] is True and body["history_note"] is None
    rows = {r["feed_code"]: r for r in body["rows"]}
    assert rows["syn_no_schedule"]["delivery"]["status"] == "not_scheduled" and rows["syn_no_schedule"]["schedule_kind"] == "not_set"
    assert rows["syn_once"]["delivery"]["status"] == "one_time" and rows["syn_once"]["schedule"]
    assert rows["syn_once"]["last_load"]["status"] == "released" and rows["syn_once"]["last_load"]["trust_score"] == 100.0
    assert sum(body["counts"].values()) == len(body["rows"]) == 2
    assert set(rows["syn_once"]) >= {"feed_id", "owner_id", "product_code", "held_loads", "open_exception_groups",
                                     "open_drift_findings", "breaking_drift", "pipeline", "next_expected", "consumers",
                                     "severity", "reasons"}
    assert isinstance(body["alerts"], list)


async def test_a_past_date_reads_the_loads_up_to_the_end_of_that_day(client, db_session):
    when = yesterday()
    feed_with(db_session, "syn_held_yesterday", DAILY, [(when, "held")])
    db_session.commit()
    day = when.date().isoformat()
    response = await client.get("/api/amaze/monitoring", headers=TEAM, params={"date": day})
    body = response.json()
    row = body["rows"][0]
    assert response.status_code == 200 and body["date"] == day and body["is_today"] is False and body["history_note"]
    assert (row["last_load"]["status"], row["held_loads"], row["severity"]) == ("held", 1, "red")
    assert row["delivery"]["status"] in ("late", "on_time")  # the load came at 06:45: on time or late by the grace
    before = (when - timedelta(days=3)).date().isoformat()
    older = (await client.get("/api/amaze/monitoring", headers=TEAM, params={"date": before})).json()["rows"][0]
    assert older["last_load"] is None and older["held_loads"] == 0


async def test_a_future_date_and_a_bad_date(client, db_session):
    feed_with(db_session, "syn_future", None, [])
    db_session.commit()
    tomorrow = (datetime.now(UTC) + timedelta(days=2)).date().isoformat()
    response = await client.get("/api/amaze/monitoring", headers=TEAM, params={"date": tomorrow})
    assert response.status_code == 200 and response.json()["outcome"] == "date_in_future" and response.json()["date"] == tomorrow
    assert (await client.get("/api/amaze/monitoring", headers=TEAM, params={"date": "not-a-date"})).status_code == 422
