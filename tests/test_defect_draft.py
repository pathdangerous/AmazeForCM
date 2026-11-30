"""Phase 7.25 T3: drafting a defect's words (plan docs/plans/phase-7.25.md, assumption 14). The DefectDrafterAgent drafts a title and
description from the evidence; it never raises a defect, assigns one or writes a proposal. The call is logged by Agent.run() like every
call (rule 4). No model is called when the source is not there."""

from __future__ import annotations

import json

import pytest
from sqlalchemy import func, select

from agents.defect_drafter import DefectDrafterAgent
from core.repositories.tables import DefectEventRow, DefectRow, ProposalLogEntry, ProposalRow
from core.steps.defect_draft import DraftReady, defect_draft_input, draft_defect
from core.steps.defects import SourceNotFound
from ports.config import Settings
from ports.llm.mock import MockProvider
from ports.storage.local import LocalBlobStore
from tests.conftest import running_app
from tests.step_chains import end_read
from tests.test_exception_fixes import a_held_load_with_three_kinds_of_group
from tests.test_exceptions_view import world  # noqa: F401 (world is a fixture)
from tests.configured import VOLUME_RULE

pytestmark = pytest.mark.anyio
TEAM, REQUESTER = {"X-Dev-User": "dev-backend-team"}, {"X-Dev-User": "dev-requester"}


def counts(session) -> dict[str, int]:
    return {name: session.scalar(select(func.count()).select_from(table)) or 0
            for name, table in (("log", ProposalLogEntry), ("proposals", ProposalRow), ("defects", DefectRow),
                                ("events", DefectEventRow))}


def agent(tmp_path) -> DefectDrafterAgent:
    return DefectDrafterAgent(provider=MockProvider(), blob_store=LocalBlobStore(tmp_path))


def test_the_input_is_the_evidence_with_the_feed_code_and_without_sample_rows_unless_they_may_be_sent(world):
    a_held_load_with_three_kinds_of_group(world)
    ref = f"{world.feed}|{VOLUME_RULE}|9"
    default = defect_draft_input(world.session, source_kind="exception_group", source_ref=ref, settings=Settings(_env_file=None))
    assert (default.source_kind, default.feed_code, default.rule_key) == ("exception_group", "syn_exceptions", VOLUME_RULE)
    assert default.evidence["rows_flagged"] == 1 and "samples" not in default.evidence
    sent = defect_draft_input(world.session, source_kind="exception_group", source_ref=ref,
                              settings=Settings(_env_file=None, send_sample_values=True))
    assert sent.evidence["samples"]


@pytest.mark.parametrize("kind, ref", [("manual", "manual|1"), ("held_load", "00000000-0000-4000-8000-0000000000aa"),
                                       ("exception_group", "nonsense")])
def test_no_evidence_is_a_typed_outcome_and_asks_no_model(world, kind, ref):
    answer = defect_draft_input(world.session, source_kind=kind, source_ref=ref, settings=Settings(_env_file=None))
    assert isinstance(answer, SourceNotFound) and answer.reason


def test_a_draft_logs_one_call_and_writes_no_defect_no_event_and_no_proposal(world, tmp_path):
    held = a_held_load_with_three_kinds_of_group(world)
    prepared = defect_draft_input(world.session, source_kind="held_load", source_ref=str(held.id), settings=Settings(_env_file=None))
    before = counts(world.session)
    end_read(world.session)
    done = draft_defect(world.session, agent=agent(tmp_path), agent_input=prepared)
    after = counts(world.session)
    assert isinstance(done, DraftReady) and done.title and done.description
    assert after == {**before, "log": before["log"] + 1}  # one logged call; nothing else moved
    entry = world.session.scalar(select(ProposalLogEntry).where(ProposalLogEntry.id == done.log_id))
    assert (entry.agent_name, entry.prompt_id, entry.prompt_version, entry.provider) == ("DefectDrafterAgent", "defect_drafter", "v1", "mock")


def test_the_draft_is_the_same_every_time(world, tmp_path):
    held = a_held_load_with_three_kinds_of_group(world)
    prepared = defect_draft_input(world.session, source_kind="held_load", source_ref=str(held.id), settings=Settings(_env_file=None))
    end_read(world.session)
    first = draft_defect(world.session, agent=agent(tmp_path), agent_input=prepared)
    second = draft_defect(world.session, agent=agent(tmp_path), agent_input=prepared)
    assert (first.title, first.description) == (second.title, second.description) and first.log_id != second.log_id


def test_what_the_model_saw_is_the_evidence_stored_with_the_call(world, tmp_path):
    held = a_held_load_with_three_kinds_of_group(world)
    prepared = defect_draft_input(world.session, source_kind="held_load", source_ref=str(held.id), settings=Settings(_env_file=None))
    end_read(world.session)
    blobs = LocalBlobStore(tmp_path)
    run = DefectDrafterAgent(provider=MockProvider(), blob_store=blobs).run(world.session, prepared)
    stored = json.loads(blobs.get(run.input_ref))
    assert stored["input"]["evidence"]["load_id"] == str(held.id) and stored["input"]["feed_code"] == "syn_exceptions"


# ---------------------------------------------------------------- the endpoint


@pytest.fixture
async def client(world, migrated_engine):
    held = a_held_load_with_three_kinds_of_group(world)
    world.held = held
    world.session.commit()
    async with running_app(engine=migrated_engine, session=world.session, settings=Settings(_env_file=None)) as c:
        yield c


async def test_the_endpoint_drafts_and_raises_nothing(client, world):
    before = counts(world.session)
    response = await client.post("/api/amaze/defects/draft", headers=TEAM,
                                 json={"source_kind": "held_load", "source_ref": str(world.held.id)})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["outcome"] == "draft_ready" and "held" in body["title"] and body["log_id"]
    assert counts(world.session) == {**before, "log": before["log"] + 1}


async def test_a_source_that_is_not_there_is_a_typed_outcome_and_logs_nothing(client, world):
    before = counts(world.session)
    for body in ({"source_kind": "manual", "source_ref": "x"},
                 {"source_kind": "held_load", "source_ref": "00000000-0000-4000-8000-0000000000aa"}):
        answer = (await client.post("/api/amaze/defects/draft", headers=TEAM, json=body)).json()
        assert answer["outcome"] == "source_not_found" and answer["reason"]
    assert counts(world.session) == before


async def test_a_requester_is_refused_and_a_malformed_body_is_422(client):
    body = {"source_kind": "held_load", "source_ref": "x"}
    assert (await client.post("/api/amaze/defects/draft", headers=REQUESTER, json=body)).status_code == 403
    for bad in ({"source_kind": "gossip", "source_ref": "x"}, {"source_kind": "held_load"}, {**body, "surprise": 1}):
        assert (await client.post("/api/amaze/defects/draft", headers=TEAM, json=bad)).status_code == 422


async def test_the_drafted_text_can_then_be_raised_by_a_person_through_the_ordinary_endpoint(client, world):
    drafted = (await client.post("/api/amaze/defects/draft", headers=TEAM,
                                 json={"source_kind": "held_load", "source_ref": str(world.held.id)})).json()
    assert counts(world.session)["defects"] == 0
    raised = (await client.post("/api/amaze/defects", headers=TEAM, json={
        "source_kind": "held_load", "source_ref": str(world.held.id), "title": drafted["title"],
        "description": drafted["description"]})).json()
    assert raised["outcome"] == "raised" and raised["defect"]["created_by"] == "dev-backend-team"
    assert counts(world.session)["defects"] == 1
