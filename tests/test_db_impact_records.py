"""Migration 0041 (phase 7.23, T4; plan docs/plans/phase-7.23.md, section 4): impact_records is append-only, one row per change and
feed (change_key is unique), has no foreign key (a record outlives its feed), and its shape is checked. By raw SQL on the test's
session; each refusal is checked by its message or constraint name."""

from __future__ import annotations

import json
import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from core.repositories.feeds import FeedRepository

INSERT = ("INSERT INTO impact_records (change_key, kind, feed_id, feed_code, product_code, severity, approved_by, summary, detail) "
          "VALUES (:key, :kind, :feed, :code, :product, :sev, :by, :summary, CAST(:detail AS jsonb))")


def add(session, **over):
    fields = dict(key=f"column_type_changed:{uuid.uuid4()}:x", kind="column_type_changed", feed=uuid.uuid4(), code="syn_x",
                  product="syn_x", sev="breaking", by="dev-backend-team", summary="BEST_DPS changed type",
                  detail=json.dumps({"items": []}))
    fields.update(over)
    session.execute(text(INSERT), fields)
    return fields["key"]


def refused(session, match: str, **over):
    with pytest.raises(DBAPIError, match=match):
        with session.begin_nested():
            add(session, **over)


def test_a_record_is_stored_without_a_feed_row_because_it_outlives_its_feed(db_session):
    key = add(db_session)  # the feed id names no feeds row: there is no foreign key
    assert db_session.execute(text("SELECT count(*) FROM impact_records WHERE change_key = :k"), {"k": key}).scalar_one() == 1


@pytest.mark.parametrize("kind", ["column_added", "column_removed", "column_type_changed", "column_ignored",
                                  "column_waiting_for_glossary", "mapping_changed", "element_version_changed", "glossary_import",
                                  "new_code_version", "schedule_changed", "feed_paused", "feed_deleted", "load_held",
                                  "delivery_missing", "delivery_late"])
def test_every_kind_of_change_is_accepted(db_session, kind):
    add(db_session, kind=kind)


@pytest.mark.parametrize("severity", ["breaking", "changed", "informational"])
def test_each_severity_is_accepted(db_session, severity):
    add(db_session, sev=severity)


def test_the_same_change_on_the_same_feed_is_refused_the_second_time(db_session):
    key = add(db_session)
    refused(db_session, "uq_impact_records_change_key", key=key)


@pytest.mark.parametrize(("over", "constraint"), [
    (dict(sev="severe"), "severity"), (dict(kind="column_exploded"), "kind"), (dict(key="  "), "change_key_present"),
    (dict(by=" "), "approved_by_present"), (dict(summary=""), "summary_present"), (dict(code=" "), "feed_code_present"),
    (dict(detail=json.dumps([1])), "detail_is_object")])
def test_a_malformed_record_names_the_check_that_refused_it(db_session, over, constraint):
    refused(db_session, constraint, **over)


def test_a_record_is_never_changed_or_deleted_or_truncated(db_session):
    key = add(db_session)
    for sql in ("UPDATE impact_records SET summary = 'edited' WHERE change_key = :k",
                "DELETE FROM impact_records WHERE change_key = :k"):
        with pytest.raises(DBAPIError, match="append-only"):
            with db_session.begin_nested():
                db_session.execute(text(sql), {"k": key})
    with pytest.raises(DBAPIError, match="append-only|TRUNCATE"):
        with db_session.begin_nested():
            db_session.execute(text("TRUNCATE impact_records"))


def test_deleting_the_feed_leaves_its_records(db_session):
    feed = FeedRepository(db_session).create_candidate(code="syn_record_outlives", name="Outlives").id
    key = add(db_session, feed=feed, code="syn_record_outlives")
    db_session.execute(text("SELECT amaze_delete_feed(:f, 'dev-operator', 'the demo is over')"), {"f": feed})
    assert db_session.execute(text("SELECT count(*) FROM feeds WHERE id = :f"), {"f": feed}).scalar_one() == 0
    assert db_session.execute(text("SELECT count(*) FROM impact_records WHERE change_key = :k"), {"k": key}).scalar_one() == 1
