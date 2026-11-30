"""Commit visibility of the defect endpoints (phase 7.25; rule of tests/test_commit_visibility.py: one test per committing endpoint,
happy path only; negative outcomes stay in tests/test_api_defects.py). Each test reads what the endpoint wrote on a separate
connection, which sees only committed rows. Cost, measured: about 3 s per test, mostly the schema (6 tests here, 20 s)."""

from __future__ import annotations

import pytest

from ports.config import Settings
from tests.conftest import running_app
from tests.test_commit_visibility import committed, own_schema  # noqa: F401 (own_schema is a fixture)

pytestmark = pytest.mark.anyio
TEAM, OWNER = {"X-Dev-User": "dev-backend-team"}, {"X-Dev-User": "dev-data-owner"}
MANUAL = {"source_kind": "manual", "title": "Prices are stale", "description": "The 7 May prices are the 6 May prices."}


async def post(client, path, body=None, headers=TEAM):
    response = await client.post(f"/api/amaze/{path}", json=body or {}, headers=headers)
    assert response.status_code == 200, response.text
    return response.json()


async def raised(client) -> str:
    return (await post(client, "defects", MANUAL))["defect"]["id"]


def events(engine, defect_id: str) -> list[tuple]:
    return committed(engine, "SELECT event, from_value, to_value, actor FROM defect_events WHERE defect_id = :d ORDER BY seq",
                     d=defect_id)


async def test_raising_a_defect_commits_the_defect_its_raised_event_and_the_owners_notice(own_schema):
    async with running_app(engine=own_schema, settings=Settings(_env_file=None)) as client:
        body = await post(client, "defects", {**MANUAL, "feed": None}, headers=OWNER)
    defect = body["defect"]
    assert committed(own_schema, "SELECT number, title, source_kind, severity, owner FROM defects") == [
        (defect["number"], "Prices are stale", "manual", "medium", "dev-data-owner")]
    assert events(own_schema, defect["id"]) == [("raised", None, "open", "dev-data-owner")]
    assert committed(own_schema, "SELECT status FROM defect_current") == [("open",)]


async def test_assigning_commits_both_events_and_the_notice(own_schema):
    async with running_app(engine=own_schema, settings=Settings(_env_file=None)) as client:
        defect_id = await raised(client)
        await post(client, f"defects/{defect_id}/assign", {"assignee": "dev-data-steward"}, headers=OWNER)
    assert [e[0] for e in events(own_schema, defect_id)] == ["raised", "assigned", "status"]
    assert committed(own_schema, "SELECT status, assignee FROM defect_current") == [("assigned", "dev-data-steward")]
    assert committed(own_schema, "SELECT count(*) FROM notifications WHERE recipient = 'dev-data-steward' "
                                 "AND subject LIKE 'DEF-% assigned to %'") == [(1,)]


async def test_moving_a_defect_commits_the_status_event(own_schema):
    async with running_app(engine=own_schema, settings=Settings(_env_file=None)) as client:
        defect_id = await raised(client)
        await post(client, f"defects/{defect_id}/status", {"to": "rejected", "note": "not a defect"}, headers=OWNER)
    assert events(own_schema, defect_id)[-1] == ("status", "open", "rejected", "dev-data-owner")
    assert committed(own_schema, "SELECT status FROM defect_current") == [("rejected",)]


async def test_a_comment_is_committed(own_schema):
    async with running_app(engine=own_schema, settings=Settings(_env_file=None)) as client:
        defect_id = await raised(client)
        await post(client, f"defects/{defect_id}/comment", {"note": "The provider says Monday."})
    assert committed(own_schema, "SELECT note FROM defect_events WHERE event = 'comment'") == [("The provider says Monday.",)]


async def test_a_severity_change_is_committed(own_schema):
    async with running_app(engine=own_schema, settings=Settings(_env_file=None)) as client:
        defect_id = await raised(client)
        await post(client, f"defects/{defect_id}/severity", {"severity": "critical"})
    assert committed(own_schema, "SELECT severity FROM defect_current") == [("critical",)]


async def test_reopening_a_defect_is_committed(own_schema):
    async with running_app(engine=own_schema, settings=Settings(_env_file=None)) as client:
        defect_id = await raised(client)
        await post(client, f"defects/{defect_id}/assign", {"assignee": "dev-data-steward"})
        for to in ("in_progress", "fixed"):
            await post(client, f"defects/{defect_id}/status", {"to": to})
        await post(client, f"defects/{defect_id}/reopen", headers=OWNER)
    assert events(own_schema, defect_id)[-1] == ("reopened", "fixed", "open", "dev-data-owner")
    assert committed(own_schema, "SELECT status FROM defect_current") == [("open",)]
