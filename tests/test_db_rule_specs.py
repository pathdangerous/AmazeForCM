"""Phase 7.38 (migration 0058; plan docs/plans/phase-7.38.md, section 9): the database's own checks of a rule_spec proposal and
of rule_previews. No step code here: each row is written as the step writes it, or wrongly on purpose.

- ck_proposals_names_a_rule_spec: no feed column, no requirement; the payload names feed_id, feed_code, asked_by (non-blank
  strings) and spec (an object). Its NULL cases (a missing or JSON-null field) are refused, never passed.
- amaze_guard_rule_preview(): a preview names a pending rule_spec proposal of its own feed, written by its asker, on a fetched
  file of that feed, and sql_sha256 is the SHA-256 of sql. rule_previews is append-only and deleted with its feed.
"""

from __future__ import annotations

import hashlib
import json
import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from core.repositories.proposals import ProposalRepository
from core.repositories.source_fetches import SourceFetchRepository
from tests.conftest import dev_user_for
from tests.configured import a_registered_feed, logged_call

ASKER = "dev-data-steward"
SQL = 'SELECT _row FROM curated WHERE ("volume" IS NOT NULL AND "volume" < 0)'
SPEC = {"combine": "all", "conditions": []}


def payload(feed, **over) -> dict:
    return {"feed_id": str(feed), "feed_code": "syn_x", "asked_by": ASKER, "request": "volume is not negative",
            "spec": SPEC, "rule_key": "volume_not_negative", "description": "Volume is not negative.", "notes": [], **over}


def insert_spec(session, feed, *, feed_column=None, **over):
    log = logged_call(session, "RuleBuilderAgent", "rule_builder")
    session.execute(text("INSERT INTO proposals (proposal_log_id, kind, payload, autonomy, required_approver_roles, feed_id) "
                         "VALUES (:l, 'rule_spec', CAST(:p AS jsonb), 'A2', ARRAY['data_steward'], :f)"),
                    {"l": log.id, "p": json.dumps(payload(feed, **over)), "f": feed_column})


@pytest.fixture
def feed(db_session, glossary):
    return a_registered_feed(db_session, "syn_rule_spec_db")


def test_a_rule_spec_of_the_right_shape_is_accepted(db_session, feed):
    insert_spec(db_session, feed)


@pytest.mark.parametrize("over, feed_column", [
    ({}, "feed"),  # a feed column
    ({"asked_by": None}, None), ({"asked_by": " "}, None), ({"feed_code": None}, None), ({"feed_id": None}, None),
    ({"feed_id": ""}, None), ({"spec": None}, None), ({"spec": []}, None), ({"asked_by": 7}, None),
])
def test_a_rule_spec_of_another_shape_is_refused(db_session, feed, over, feed_column):
    with pytest.raises(DBAPIError, match="ck_proposals_names_a_rule_spec"), db_session.begin_nested():
        insert_spec(db_session, feed, feed_column=feed if feed_column else None, **over)


def test_a_missing_field_is_refused_not_passed(db_session, feed):
    log = logged_call(db_session, "RuleBuilderAgent", "rule_builder")
    with pytest.raises(DBAPIError, match="ck_proposals_names_a_rule_spec"), db_session.begin_nested():
        db_session.execute(text("INSERT INTO proposals (proposal_log_id, kind, payload, autonomy, required_approver_roles) "
                                "VALUES (:l, 'rule_spec', '{}'::jsonb, 'A2', ARRAY['data_steward'])"), {"l": log.id})


# ---------------------------------------------------------------- rule_previews


@pytest.fixture
def spec_and_fetch(db_session, feed):
    proposal = ProposalRepository(db_session).create(
        proposal_log_id=logged_call(db_session, "RuleBuilderAgent", "rule_builder").id, kind="rule_spec",
        payload=payload(feed), autonomy="A2", required_approver_roles=["data_steward"])
    fetch = SourceFetchRepository(db_session).record(feed_id=feed, outcome="fetched", blob_ref="raw/x.csv", size_bytes=1)
    return proposal, fetch


def preview(session, feed, proposal_id, fetch_id, **over):
    row = {"feed_id": feed, "proposal_id": proposal_id, "user_id": ASKER, "sql": SQL,
           "sql_sha256": hashlib.sha256(SQL.encode()).hexdigest(), "spec": json.dumps(SPEC), "fetch_id": fetch_id,
           "file_sha256": "0" * 64, "rows": 10, "flagged": 2, **over}
    session.execute(text("INSERT INTO rule_previews (feed_id, proposal_id, user_id, sql, sql_sha256, spec, fetch_id, "
                         "file_sha256, rows, flagged) VALUES (:feed_id, :proposal_id, :user_id, :sql, :sql_sha256, "
                         "CAST(:spec AS jsonb), :fetch_id, :file_sha256, :rows, :flagged)"), row)


def test_a_preview_by_the_asker_on_a_fetched_file_of_the_feed_is_written(db_session, feed, spec_and_fetch):
    proposal, fetch = spec_and_fetch
    preview(db_session, feed, proposal.id, fetch.id)
    assert db_session.scalar(text("SELECT count(*) FROM rule_previews")) == 1


@pytest.mark.parametrize("change, message", [
    ("user", "asked"), ("sha", "SHA-256"), ("fetch_outcome", "fetched file"), ("other_feed_fetch", "fetched file"),
    ("decided", "pending"), ("not_a_spec", "rule_spec"), ("other_feed", "rule_spec"),
])
def test_a_preview_the_guard_refuses(db_session, feed, spec_and_fetch, change, message):
    proposal, fetch = spec_and_fetch
    over, target = {}, proposal.id
    if change == "user":
        over["user_id"] = "dev-operator"
    elif change == "sha":
        over["sql_sha256"] = "f" * 64
    elif change == "fetch_outcome":
        over["fetch_id"] = SourceFetchRepository(db_session).record(feed_id=feed, outcome="source_down", blob_ref=None,
                                                                    size_bytes=None, detail="down").id
    elif change == "other_feed_fetch":
        other = a_registered_feed(db_session, "syn_rule_spec_other")
        over["fetch_id"] = SourceFetchRepository(db_session).record(feed_id=other, outcome="fetched",
                                                                    blob_ref="raw/y.csv", size_bytes=1).id
    elif change == "decided":
        ProposalRepository(db_session).record_decision(proposal.id, user=dev_user_for("data_steward"), decision="rejected",
                                                       note="abandoned")
    elif change == "not_a_spec":
        target = logged_call(db_session, "X", "x").id  # not even a proposal: a log row's id
    elif change == "other_feed":
        over["feed_id"] = a_registered_feed(db_session, "syn_rule_spec_third")
        over["fetch_id"] = SourceFetchRepository(db_session).record(feed_id=over["feed_id"], outcome="fetched",
                                                                    blob_ref="raw/z.csv", size_bytes=1).id
    with pytest.raises(DBAPIError, match=message), db_session.begin_nested():
        preview(db_session, over.pop("feed_id", feed), target, over.pop("fetch_id", fetch.id), **over)


def test_rule_previews_are_append_only(db_session, feed, spec_and_fetch):
    proposal, fetch = spec_and_fetch
    preview(db_session, feed, proposal.id, fetch.id)
    for statement in ("UPDATE rule_previews SET rows = 11", "DELETE FROM rule_previews", "TRUNCATE rule_previews"):
        with pytest.raises(DBAPIError, match="append-only|TRUNCATE"), db_session.begin_nested():
            db_session.execute(text(statement))


def test_previews_are_deleted_with_their_feed_and_the_rule_spec_proposal_stays(db_session, feed, spec_and_fetch):
    proposal, fetch = spec_and_fetch
    preview(db_session, feed, proposal.id, fetch.id)
    db_session.execute(text("SELECT amaze_delete_feed(:f, 'dev-operator', 'Synthetic test feed.')"), {"f": feed})
    assert db_session.scalar(text("SELECT count(*) FROM rule_previews")) == 0
    assert db_session.scalar(text("SELECT status FROM proposals WHERE id = :p"), {"p": proposal.id}) == "pending"
    assert db_session.scalar(text("SELECT count(*) FROM feeds WHERE id = :f"), {"f": feed}) == 0


def test_a_preview_with_no_such_feed_is_refused(db_session, spec_and_fetch):
    proposal, fetch = spec_and_fetch
    with pytest.raises(DBAPIError), db_session.begin_nested():
        preview(db_session, uuid.uuid4(), proposal.id, fetch.id)
