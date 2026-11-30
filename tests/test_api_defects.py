"""Phase 7.25 T2: the defect write endpoints (plan docs/plans/phase-7.25.md). Every answer is a typed outcome in a 200 body; a
requester is refused (403); a malformed body or a blank title is 422. The steps themselves are tested in
tests/test_defects_raise.py and tests/test_defects_steps.py; the commits in tests/test_commit_visibility_defects.py."""

from __future__ import annotations

import uuid

import pytest

from ports.config import Settings
from tests.conftest import running_app

pytestmark = pytest.mark.anyio
TEAM, STEWARD, OWNER, REQUESTER = ({"X-Dev-User": u} for u in ("dev-backend-team", "dev-data-steward", "dev-data-owner",
                                                                "dev-requester"))
MANUAL = {"source_kind": "manual", "title": "Prices are stale", "description": "The 7 May prices are the 6 May prices."}


@pytest.fixture
async def client(db_session, migrated_engine):
    async with running_app(engine=migrated_engine, session=db_session, settings=Settings(_env_file=None)) as c:
        yield c


async def post(client, path, body=None, headers=TEAM, expect=200):
    response = await client.post(f"/api/amaze/{path}", json=body or {}, headers=headers)
    assert response.status_code == expect, response.text
    return response.json()


async def raised(client, **over):
    body = await post(client, "defects", {**MANUAL, **over})
    assert body["outcome"] == "raised", body
    return body["defect"]


async def test_a_manual_defect_is_raised_and_numbered(client):
    body = await post(client, "defects", MANUAL)
    assert body["outcome"] == "raised"
    defect = body["defect"]
    assert defect["number"].startswith("DEF-") and defect["status"] == "open" and defect["severity"] == "medium"
    assert (defect["source_kind"], defect["created_by"], defect["owner"]) == ("manual", "dev-backend-team", "dev-backend-team")


async def test_a_requester_may_not_act(client):
    assert (await client.post("/api/amaze/defects", json=MANUAL, headers=REQUESTER)).status_code == 403


@pytest.mark.parametrize("over", [dict(title="   "), dict(title="x" * 201), dict(description="y" * 4001),
                                  dict(source_kind="gossip"), dict(severity="urgent"), dict(surprise=1)])
async def test_a_malformed_raise_is_422(client, over):
    response = await client.post("/api/amaze/defects", json={**MANUAL, **over}, headers=TEAM)
    assert response.status_code == 422, response.text


async def test_a_source_that_is_not_there_is_a_typed_outcome_with_a_reason(client):
    body = await post(client, "defects", {"source_kind": "held_load", "source_ref": str(uuid.uuid4()), "title": "Held"})
    assert body["outcome"] == "source_not_found" and body["reason"]


async def test_a_defect_walks_the_lifecycle_through_the_endpoints(client):
    defect = await raised(client)
    path = f"defects/{defect['id']}"
    assigned = await post(client, f"{path}/assign", {"assignee": "dev-data-steward"}, headers=OWNER)
    assert assigned["outcome"] == "defect_changed" and assigned["defect"]["status"] == "assigned"
    for to in ("in_progress", "fixed", "verified", "closed"):
        moved = await post(client, f"{path}/status", {"to": to}, headers=STEWARD)
        assert (moved["outcome"], moved["defect"]["status"]) == ("defect_changed", to)
    reopened = await post(client, f"{path}/reopen", headers=OWNER)
    assert (reopened["outcome"], reopened["defect"]["status"]) == ("defect_changed", "open")


async def test_a_refused_move_is_a_typed_outcome_naming_what_is_open(client):
    defect = await raised(client)
    body = await post(client, f"defects/{defect['id']}/status", {"to": "closed"})
    assert body["outcome"] == "move_not_allowed" and body["allowed"] == ["assigned", "rejected", "duplicate", "wont_fix"]
    assert (await post(client, f"defects/{defect['id']}/status", {"to": "wont_fix"}))["outcome"] == "reason_required"
    assert (await post(client, f"defects/{defect['id']}/status", {"to": "duplicate"}))["outcome"] == "duplicate_target_required"
    assert (await post(client, f"defects/{defect['id']}/assign", {"assignee": "dev-requester"}))["outcome"] == "assignee_not_allowed"
    assert (await post(client, f"defects/{defect['id']}/reopen"))["outcome"] == "not_reopenable"


async def test_comment_and_severity_and_an_unknown_defect(client):
    defect = await raised(client)
    path = f"defects/{defect['id']}"
    assert (await post(client, f"{path}/comment", {"note": "The provider says Monday."}))["outcome"] == "defect_changed"
    assert (await client.post(f"/api/amaze/{path}/comment", json={"note": "  "}, headers=TEAM)).status_code == 422
    changed = await post(client, f"{path}/severity", {"severity": "critical", "note": "trading stops"})
    assert changed["defect"]["severity"] == "critical"
    assert (await client.post(f"/api/amaze/{path}/severity", json={"severity": "urgent"}, headers=TEAM)).status_code == 422
    ghost = f"defects/{uuid.uuid4()}"
    for tail, body in (("assign", {"assignee": "dev-data-steward"}), ("status", {"to": "rejected"}), ("comment", {"note": "x"}),
                       ("severity", {"severity": "low"}), ("reopen", {})):
        assert (await post(client, f"{ghost}/{tail}", body))["outcome"] == "defect_not_found"
