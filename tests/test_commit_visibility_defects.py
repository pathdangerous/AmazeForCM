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
MANAGER = {"X-Dev-User": "dev-exceptions"}  # phase 7.26: assign, status, severity and reopen are the exception manager's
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
        await post(client, f"defects/{defect_id}/assign", {"assignee": "dev-data-steward"}, headers=MANAGER)
    assert [e[0] for e in events(own_schema, defect_id)] == ["raised", "assigned", "status"]
    assert committed(own_schema, "SELECT status, assignee FROM defect_current") == [("assigned", "dev-data-steward")]
    assert committed(own_schema, "SELECT count(*) FROM notifications WHERE recipient = 'dev-data-steward' "
                                 "AND subject LIKE 'DEF-% assigned to %'") == [(1,)]


async def test_moving_a_defect_commits_the_status_event(own_schema):
    async with running_app(engine=own_schema, settings=Settings(_env_file=None)) as client:
        defect_id = await raised(client)
        await post(client, f"defects/{defect_id}/status", {"to": "rejected", "note": "not a defect"}, headers=MANAGER)
    assert events(own_schema, defect_id)[-1] == ("status", "open", "rejected", "dev-exceptions")
    assert committed(own_schema, "SELECT status FROM defect_current") == [("rejected",)]


async def test_a_comment_is_committed(own_schema):
    async with running_app(engine=own_schema, settings=Settings(_env_file=None)) as client:
        defect_id = await raised(client)
        await post(client, f"defects/{defect_id}/comment", {"note": "The provider says Monday."})
    assert committed(own_schema, "SELECT note FROM defect_events WHERE event = 'comment'") == [("The provider says Monday.",)]


async def test_a_severity_change_is_committed(own_schema):
    async with running_app(engine=own_schema, settings=Settings(_env_file=None)) as client:
        defect_id = await raised(client)
        await post(client, f"defects/{defect_id}/severity", {"severity": "critical"}, headers=MANAGER)
    assert committed(own_schema, "SELECT severity FROM defect_current") == [("critical",)]


async def test_drafting_commits_the_logged_call_and_nothing_else(own_schema, tmp_path):
    """Phase 7.25, T3: Agent.run() commits its call row in its own short transaction; the draft writes no defect and no proposal."""
    from apps.api.deps import get_blob_store_port
    from apps.api.main import app
    from ports.db import get_sessionmaker
    from ports.storage.local import LocalBlobStore
    from tests.configured import certified_load, live_feed

    with get_sessionmaker(own_schema)() as session:
        feed = live_feed(session)
        held = certified_load(session, feed, "held")
        session.commit()
    async with running_app(engine=own_schema, settings=Settings(_env_file=None)) as client:
        app.dependency_overrides[get_blob_store_port] = lambda: LocalBlobStore(tmp_path / "blob")
        drafted = await post(client, "defects/draft", {"source_kind": "held_load", "source_ref": str(held.id)})
    assert drafted["outcome"] == "draft_ready"
    assert committed(own_schema, "SELECT agent_name, prompt_id, prompt_version FROM proposal_log "
                                 "WHERE agent_name = 'DefectDrafterAgent'") == [("DefectDrafterAgent", "defect_drafter", "v1")]
    assert committed(own_schema, "SELECT (SELECT count(*) FROM defects), (SELECT count(*) FROM defect_events), "
                                 "(SELECT count(*) FROM proposals WHERE proposal_log_id = :l)", l=drafted["log_id"]) == [(0, 0, 0)]


async def test_dismissing_a_suggestion_is_committed(own_schema):
    """Phase 7.25, T4: the dismissal row rides the endpoint's own commit."""
    async with running_app(engine=own_schema, settings=Settings(_env_file=None)) as client:
        done = await post(client, "defects/suggestions/dismiss",
                          {"source_kind": "rule_failure", "source_ref": "f|r", "marker": "load-5", "note": "known"})
    assert done["outcome"] == "suggestion_dismissed"
    assert committed(own_schema, "SELECT source_kind, source_ref, marker, dismissed_by, note FROM defect_dismissals") == [
        ("rule_failure", "f|r", "load-5", "dev-backend-team", "known")]


async def test_reopening_a_defect_is_committed(own_schema):
    async with running_app(engine=own_schema, settings=Settings(_env_file=None)) as client:
        defect_id = await raised(client)
        await post(client, f"defects/{defect_id}/assign", {"assignee": "dev-data-steward"}, headers=MANAGER)
        for to in ("in_progress", "fixed"):
            await post(client, f"defects/{defect_id}/status", {"to": to}, headers=MANAGER)
        await post(client, f"defects/{defect_id}/reopen", headers=MANAGER)
    assert events(own_schema, defect_id)[-1] == ("reopened", "fixed", "open", "dev-exceptions")
    assert committed(own_schema, "SELECT status FROM defect_current") == [("open",)]
