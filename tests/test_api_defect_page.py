"""Phase 7.25 T5: GET /api/amaze/defects and GET /api/amaze/defects/{id} (plan docs/plans/phase-7.25.md, assumptions 12 and 18). Read
only, any backend role; the typed answers are 200 bodies. The reads are tested in tests/test_defect_page.py."""

from __future__ import annotations

import uuid

import pytest

from ports.config import Settings
from tests.conftest import running_app

pytestmark = pytest.mark.anyio
TEAM, STEWARD, REQUESTER = ({"X-Dev-User": u} for u in ("dev-backend-team", "dev-data-steward", "dev-requester"))


@pytest.fixture
async def client(db_session, migrated_engine):
    async with running_app(engine=migrated_engine, session=db_session, settings=Settings(_env_file=None)) as c:
        yield c


async def raise_one(client, title="Prices are stale", severity="high"):
    r = await client.post("/api/amaze/defects", headers=TEAM, json={
        "source_kind": "manual", "title": title, "description": "Details.", "severity": severity})
    assert r.json()["outcome"] == "raised", r.text
    return r.json()["defect"]


async def test_an_empty_repository_is_a_typed_answer_with_the_sla(client):
    body = (await client.get("/api/amaze/defects", headers=STEWARD)).json()
    assert body["outcome"] == "no_defects" and body["reason"] == "no_defects_raised"
    assert body["sla_days"] == {"critical": 1, "high": 3, "medium": 7, "low": 14} and body["counts"]["active"] == 0


async def test_the_list_filters_and_counts(client):
    a, b = await raise_one(client, "a", "high"), await raise_one(client, "b", "low")
    moved = await client.post(f"/api/amaze/defects/{b['id']}/status", headers={"X-Dev-User": "dev-exceptions"},
                              json={"to": "rejected", "note": "no"})  # phase 7.26: the exception manager moves it
    assert moved.json()["outcome"] == "defect_changed"
    everything = (await client.get("/api/amaze/defects", headers=STEWARD)).json()
    assert everything["outcome"] == "defects_found" and everything["total"] == 2 and everything["page_size"] == 25
    assert [d["number"] for d in everything["defects"]] == [b["number"], a["number"]]  # newest first
    assert everything["counts"]["by_status"]["rejected"] == 1 and everything["counts"]["by_severity"]["high"] == 1
    active = (await client.get("/api/amaze/defects?status=active", headers=STEWARD)).json()
    assert [d["id"] for d in active["defects"]] == [a["id"]]
    row = active["defects"][0]
    assert row["overdue"] is False and row["recurred"] is False and row["next_load_passed"] is None and row["due_at"]
    none = (await client.get("/api/amaze/defects?severity=critical", headers=STEWARD)).json()
    assert (none["outcome"], none["reason"]) == ("no_defects", "nothing_matches_the_filters")


@pytest.mark.parametrize("query", ["status=gossip", "severity=urgent", "source=gossip", "page=0", "age=-5"])
async def test_a_malformed_filter_is_422(client, query):
    assert (await client.get(f"/api/amaze/defects?{query}", headers=STEWARD)).status_code == 422


async def test_a_requester_is_refused(client):
    assert (await client.get("/api/amaze/defects", headers=REQUESTER)).status_code == 403
    assert (await client.get(f"/api/amaze/defects/{uuid.uuid4()}", headers=REQUESTER)).status_code == 403


async def test_one_defect_has_its_evidence_timeline_and_moves(client):
    a = await raise_one(client)
    await client.post(f"/api/amaze/defects/{a['id']}/comment", headers=STEWARD, json={"note": "Looking."})
    body = (await client.get(f"/api/amaze/defects/{a['id']}", headers=STEWARD)).json()
    assert body["outcome"] == "defect_found" and body["description"] == "Details."
    assert body["evidence"] == {"entered_by": "dev-backend-team"}
    assert [e["event"] for e in body["events"]] == ["raised", "comment"] and body["events"][1]["note"] == "Looking."
    assert body["allowed_moves"] == ["assigned", "rejected", "duplicate", "wont_fix"] and body["defect"]["number"] == a["number"]


async def test_an_unknown_defect_is_a_typed_outcome(client):
    body = (await client.get(f"/api/amaze/defects/{uuid.uuid4()}", headers=STEWARD)).json()
    assert body["outcome"] == "defect_not_found"
    assert (await client.get("/api/amaze/defects/not-a-uuid", headers=STEWARD)).status_code == 422
