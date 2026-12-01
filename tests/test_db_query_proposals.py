"""Migration 0045 (phase 7.27, T2): a `query_spec` proposal has no feed and no requirement, and names its product, who asked
and the spec; the requester who asked can approve it with the guards that exist. Every NULL case of
ck_proposals_names_a_query is here (tests/test_migrations.py lists it as reviewed)."""

from __future__ import annotations

import json

import pytest
from sqlalchemy import text

from core.repositories.feeds import FeedRepository
from core.repositories.proposals import ProposalRepository
from tests.conftest import dev_user_for
from tests.test_db_onboarding_guards import refused

INSERT = ("INSERT INTO proposals (proposal_log_id, kind, payload, autonomy, required_approver_roles, feed_id, requirement_id, "
          "origin) VALUES (:log, 'query_spec', CAST(:payload AS jsonb), 'A2', ARRAY['requester'], :feed, :requirement, "
          "'agent') RETURNING id")
GOOD = {"product_code": "syn_loadable", "asked_by": "dev-requester", "request": "r",
        "spec": {"columns": ["volume"], "filters": [], "sort": []}, "notes": []}


@pytest.fixture
def log(logged_call):
    return logged_call.id


def args(log, payload=GOOD, feed=None, requirement=None) -> dict:
    return {"log": log, "payload": json.dumps(payload), "feed": feed, "requirement": requirement}


def test_a_query_spec_proposal_with_no_feed_and_no_requirement_is_accepted(db_session, log):
    assert db_session.execute(text(INSERT), args(log)).scalar_one()


@pytest.mark.parametrize("payload", [
    {**GOOD, "product_code": ""}, {**GOOD, "product_code": "  "}, {**GOOD, "product_code": None}, {**GOOD, "product_code": 7},
    {**GOOD, "asked_by": ""}, {**GOOD, "asked_by": None}, {**GOOD, "asked_by": 5},
    {**GOOD, "spec": None}, {**GOOD, "spec": "x"}, {**GOOD, "spec": [1]},
    {k: v for k, v in GOOD.items() if k != "product_code"}, {k: v for k, v in GOOD.items() if k != "asked_by"},
    {k: v for k, v in GOOD.items() if k != "spec"},
])
def test_a_query_spec_proposal_missing_or_blanking_a_field_is_refused(db_session, log, payload):
    refused(db_session, "names_a_query", INSERT, **args(log, payload))


def test_a_query_spec_proposal_with_a_feed_is_refused(db_session, log):
    feed = FeedRepository(db_session).create_candidate(code="syn_q", name="q", source_code="syn_q", connector="local_file",
                                                       source_ref="files/q.csv").id
    refused(db_session, "names_a_query", INSERT, **args(log, feed=feed))


def test_a_query_spec_proposal_with_a_requirement_is_refused(db_session, log):
    from core.repositories.requirements import RequirementRepository

    requirement = RequirementRepository(db_session).create(requester_id="dev-requester", title="t").id
    refused(db_session, "names_a_query", INSERT, **args(log, requirement=requirement))


def test_the_requester_approves_and_rejects_it_through_the_existing_guards(db_session, logged_call):
    repo = ProposalRepository(db_session)
    first = repo.create(proposal_log_id=logged_call.id, kind="query_spec", payload=GOOD, autonomy="A2",
                        required_approver_roles=["requester"])
    second = repo.create(proposal_log_id=logged_call.id, kind="query_spec", payload=GOOD, autonomy="A2",
                         required_approver_roles=["requester"])
    requester = dev_user_for("requester")
    repo.record_decision(first.id, user=requester, decision="approved", note="edited")
    repo.record_decision(second.id, user=requester, decision="rejected", note="started over")
    assert (repo.get(first.id).status, repo.get(second.id).status) == ("approved", "rejected")
