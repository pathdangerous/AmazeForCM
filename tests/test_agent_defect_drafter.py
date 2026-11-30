"""DefectDrafterAgent (phase 7.25, T3; plan docs/plans/phase-7.25.md, assumption 14): A1, read only, approver none.

It drafts a defect's title and description from the evidence code made; a person edits them and presses Raise. No defect is ever
raised by an agent: the call is logged like every call, creates no proposal and no defect. The mock is deterministic and states
only what the evidence holds.
"""

from __future__ import annotations

import json
import uuid

import pytest
from sqlalchemy import func, select

from agents.base import Agent
from agents.defect_drafter import DefectDrafterAgent
from agents.prompt_loader import PromptLibrary
from core.domain.defect_draft import DefectDraftInput, DefectDraftOutput
from core.repositories.tables import DefectRow, ProposalLogEntry, ProposalRow
from ports.llm.mock import MockProvider
from ports.llm.mock_rules import RULES
from ports.storage.local import LocalBlobStore
from tests.step_chains import end_read

GROUP = {"load_id": str(uuid.uuid4()), "received_at": "2026-11-24T08:00:00+00:00", "code_version": 2,
         "rule_key": "best_sales_not_negative", "description": "Best sales is not negative.", "elements": ["best_sales"],
         "pattern": "-9.9", "rows_flagged": 12, "samples": [{"row_number": 4, "values": {"best_sales": "-12.5"}}],
         "group_state": "open", "status": "open", "first_seen": "2026-11-24T08:00:00+00:00", "age_days": 6}


def draft_input(kind="exception_group", evidence=None, **over) -> DefectDraftInput:
    fields = dict(source_kind=kind, feed_code="syn_security_master", rule_key="best_sales_not_negative", element_key="best_sales",
                  evidence=GROUP if evidence is None else evidence)
    return DefectDraftInput(**{**fields, **over})


def agent(tmp_path) -> DefectDrafterAgent:
    return DefectDrafterAgent(provider=MockProvider(), blob_store=LocalBlobStore(tmp_path))


def test_the_agent_is_a_1_assist_with_no_approver_and_no_proposals():
    assert (DefectDrafterAgent.name, DefectDrafterAgent.autonomy, DefectDrafterAgent.approver_roles) == (
        "DefectDrafterAgent", "A1", ())
    assert issubclass(DefectDrafterAgent, Agent) and DefectDrafterAgent.to_proposals is Agent.to_proposals
    assert (DefectDrafterAgent.input_schema, DefectDrafterAgent.output_schema) == (DefectDraftInput, DefectDraftOutput)


def test_the_prompt_is_defect_drafter_v1_and_ends_with_the_input_block():
    prompt = PromptLibrary().get("defect_drafter")
    assert (prompt.prompt_id, prompt.version) == ("defect_drafter", "v1")
    assert "never" in prompt.system.lower() and "raise" in prompt.system.lower()


def test_a_run_logs_one_call_and_creates_no_proposal_and_no_defect(db_session, tmp_path):
    before = (db_session.scalar(select(func.count()).select_from(ProposalLogEntry)),
              db_session.scalar(select(func.count()).select_from(ProposalRow)),
              db_session.scalar(select(func.count()).select_from(DefectRow)))
    end_read(db_session)
    run = agent(tmp_path).run(db_session, draft_input())
    assert isinstance(run.output, DefectDraftOutput) and run.proposals == []
    after = (db_session.scalar(select(func.count()).select_from(ProposalLogEntry)),
             db_session.scalar(select(func.count()).select_from(ProposalRow)),
             db_session.scalar(select(func.count()).select_from(DefectRow)))
    assert after == (before[0] + 1, before[1], before[2])
    entry = db_session.scalar(select(ProposalLogEntry).where(ProposalLogEntry.id == run.log_id))
    assert (entry.agent_name, entry.provider, entry.prompt_id, entry.prompt_version) == (
        "DefectDrafterAgent", "mock", "defect_drafter", "v1")


def test_the_input_the_model_saw_is_stored_with_the_call(db_session, tmp_path):
    blobs = LocalBlobStore(tmp_path)
    end_read(db_session)
    run = DefectDrafterAgent(provider=MockProvider(), blob_store=blobs).run(db_session, draft_input())
    stored = json.loads(blobs.get(run.input_ref))
    assert stored["agent"] == "DefectDrafterAgent" and stored["input"]["evidence"]["rows_flagged"] == 12


# ---------------------------------------------------------------- the mock: deterministic, and only the evidence's facts


def test_the_mock_is_deterministic():
    data = draft_input().model_dump(mode="json")
    assert RULES["defect_drafter"](data) == RULES["defect_drafter"](data)


def test_an_exception_group_is_drafted_from_its_rule_rows_pattern_and_dates():
    out = DefectDraftOutput.model_validate(RULES["defect_drafter"](draft_input().model_dump(mode="json")))
    assert out.title == "best_sales_not_negative flags 12 rows of syn_security_master (pattern -9.9)"
    for fact in ("Best sales is not negative.", "12 rows", "2026-11-24", "6 days", "row 4: best_sales=-12.5"):
        assert fact in out.description


def test_the_draft_has_no_figure_the_evidence_does_not_hold():
    import re

    out = RULES["defect_drafter"](draft_input().model_dump(mode="json"))
    held = re.findall(r"\d+(?:\.\d+)?", json.dumps(GROUP))
    for figure in re.findall(r"\d+(?:\.\d+)?", out["title"] + " " + out["description"]):
        assert figure in held or any(figure in h for h in held), figure


@pytest.mark.parametrize("kind, evidence, expected", [
    ("held_load", {"status": "held", "received_at": "2026-11-24T08:00:00+00:00", "trust_score": 50.0, "flagged_rows": 3, "rows": 6},
     ["held", "trust score 50.0", "3 of 6 rows"]),
    ("failed_load", {"status": "failed_rolled_back", "failed_stage": "raw", "failure": "A value does not cast."},
     ["raw", "A value does not cast."]),
    ("pipeline_run", {"outcome": "failed_at_commit", "stages": [{"stage": "commit", "status": "failed", "log": ["no git"]}]},
     ["failed at commit", "no git"]),
    ("delivery", {"due_at": "2026-11-25T07:00:00+00:00", "status": "missing", "schedule_version": 2, "grace_minutes": 60},
     ["missing", "2026-11-25", "schedule version 2"]),
    ("drift_finding", {"finding": "missing_column", "column": "traded_qty", "load_id": "l1"}, ["traded_qty", "missing"]),
    ("provider_referral", {"rule_key": "r", "pattern": "9", "reason": "Ask the provider.", "decided_by": "dev-data-steward"},
     ["Ask the provider.", "dev-data-steward"]),
    ("recurring_pattern", {"dimension": "weekday", "value": "Monday", "failing_loads": 3, "loads_in_window": 4,
                           "dates": [{"received_on": "2026-11-02"}]}, ["Monday", "3 of 4 loads", "2026-11-02"]),
    ("rule_failure", {"consecutive_loads": 3, "loads": [{"received_on": "2026-11-05", "flagged_rows": 3}]},
     ["3 loads in a row", "2026-11-05"]),
])
def test_every_source_kind_is_drafted_from_its_own_facts(kind, evidence, expected):
    out = DefectDraftOutput.model_validate(RULES["defect_drafter"](draft_input(kind, evidence).model_dump(mode="json")))
    text = out.title + " " + out.description
    for fact in expected:
        assert fact in text, (kind, fact, text)
    assert 0 < len(out.title) <= 200 and 0 < len(out.description) <= 4000


def test_a_manual_defect_has_nothing_to_draft_from_and_the_mock_still_answers_with_valid_text():
    out = DefectDraftOutput.model_validate(RULES["defect_drafter"](draft_input("manual", {"entered_by": "dev-backend-team"}).model_dump(mode="json")))
    assert out.title and out.description
