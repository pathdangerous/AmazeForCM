"""Migration 0045 (phase 7.27, T3): query_runs, the append-only record of every run of a consumer's query (who, which product, which
release, the spec and its hash, rows and milliseconds). No foreign key: a run outlives its product and feed (the 7.23 and 7.25
pattern). Every NULL case of its checks is here (tests/test_migrations.py lists them as reviewed)."""

from __future__ import annotations

import json
import uuid

import pytest
from sqlalchemy import text

from tests.test_db_onboarding_guards import refused

HASH = "a" * 64
SPEC = json.dumps({"columns": ["volume"], "filters": [], "sort": []})
INSERT = ("INSERT INTO query_runs (user_id, product_id, product_code, load_id, kind, spec, spec_hash, proposed_spec_hash, "
          "saved_query_id, saved_query_version, rows_matched, rows_returned, ms) VALUES (:user_id, :product_id, 'syn_x', :load_id, "
          ":kind, CAST(:spec AS jsonb), :spec_hash, :proposed, :saved, :version, :matched, :returned, :ms) RETURNING id")


def row(**more) -> dict:
    return {"user_id": "dev-requester", "product_id": uuid.uuid4(), "load_id": uuid.uuid4(), "kind": "view", "spec": SPEC,
            "spec_hash": HASH, "proposed": None, "saved": None, "version": None, "matched": 5, "returned": 5, "ms": 3, **more}


def add(session, **more):
    return session.execute(text(INSERT), row(**more)).scalar_one()


def test_a_run_is_recorded_with_its_defaults(db_session):
    run_id = add(db_session)
    got = db_session.execute(text("SELECT dropped, edited, created_at IS NOT NULL, proposal_id FROM query_runs WHERE id = :i"),
                             {"i": run_id}).one()
    assert (got[0], got[1], got[2], got[3]) == ([], False, True, None)


@pytest.mark.parametrize("more", [{"kind": "delete"}, {"kind": None}, {"user_id": ""}, {"user_id": "  "}, {"spec": "[]"},
                                  {"spec": "null"}, {"spec_hash": "abc"}, {"spec_hash": "A" * 64}, {"proposed": "xyz"},
                                  {"matched": -1}, {"returned": -1}, {"ms": -1}, {"returned": 6},
                                  {"saved": uuid.uuid4()}, {"version": 2}])
def test_a_run_that_breaks_a_check_is_refused(db_session, more):
    refused(db_session, "ck_query_runs|null value|violates", INSERT, **row(**more))


def test_the_optional_hash_and_the_saved_query_pair_are_accepted_when_complete(db_session):
    add(db_session, proposed="b" * 64)
    add(db_session, saved=uuid.uuid4(), version=3)


def test_a_run_cannot_be_changed_or_removed(db_session):
    run_id = add(db_session)
    refused(db_session, "append-only", "UPDATE query_runs SET ms = 1 WHERE id = :i", i=run_id)
    refused(db_session, "append-only", "DELETE FROM query_runs WHERE id = :i", i=run_id)
    refused(db_session, "TRUNCATE refused", "TRUNCATE query_runs")


def test_a_run_names_no_foreign_key_so_it_outlives_its_product(db_session):
    fks = db_session.execute(text("SELECT count(*) FROM pg_constraint WHERE conrelid = 'query_runs'::regclass AND contype = 'f'")).scalar_one()
    assert fks == 0
