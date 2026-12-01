"""Migration 0045 (phase 7.27, T4): a user's saved queries. A saved query and its versions and events are append-only; a version is the
previous one plus 1 and is written by the saved query's owner; an archive is the owner's, once. A saved query names no product row
by foreign key, so it outlives its product (plan docs/plans/phase-7.27.md, assumption 11)."""

from __future__ import annotations

import json
import uuid

import pytest
from sqlalchemy import text

from tests.test_db_onboarding_guards import refused

SPEC = json.dumps({"columns": ["volume"], "filters": [], "sort": []})
QUERY = "INSERT INTO saved_queries (owner_id, product_id, product_code) VALUES (:owner, :product, 'syn_x') RETURNING id"
VERSION = ("INSERT INTO saved_query_versions (saved_query_id, version, name, spec, spec_hash, created_by) "
           "VALUES (:q, :version, :name, CAST(:spec AS jsonb), :hash, :by) RETURNING id")
EVENT = "INSERT INTO saved_query_events (saved_query_id, event, by) VALUES (:q, :event, :by) RETURNING id"


def saved(session, owner="dev-requester") -> str:
    return session.execute(text(QUERY), {"owner": owner, "product": uuid.uuid4()}).scalar_one()


def version(session, q, number, *, name="US tech high P/E", spec=SPEC, hash="d" * 64, by="dev-requester") -> dict:
    return {"q": q, "version": number, "name": name, "spec": spec, "hash": hash, "by": by}


def add(session, q, number, **more):
    return session.execute(text(VERSION), version(session, q, number, **more)).scalar_one()


def test_a_saved_query_grows_one_version_at_a_time(db_session):
    q = saved(db_session)
    add(db_session, q, 1)
    add(db_session, q, 2, name="Renamed")
    assert db_session.execute(text("SELECT version, name FROM saved_query_versions WHERE saved_query_id = :q ORDER BY version"),
                              {"q": q}).all() == [(1, "US tech high P/E"), (2, "Renamed")]


@pytest.mark.parametrize("number", [2, 3, 0])
def test_the_first_version_is_1(db_session, number):
    refused(db_session, "version", VERSION, **version(db_session, saved(db_session), number))


def test_a_version_must_follow_the_previous_one_and_never_repeat(db_session):
    q = saved(db_session)
    add(db_session, q, 1)
    refused(db_session, "version", VERSION, **version(db_session, q, 3))
    refused(db_session, "uq_saved_query_versions|duplicate|version", VERSION, **version(db_session, q, 1))


def test_only_the_owner_writes_a_version(db_session):
    q = saved(db_session)
    refused(db_session, "owner", VERSION, **version(db_session, q, 1, by="someone-else"))
    add(db_session, q, 1)
    refused(db_session, "owner", VERSION, **version(db_session, q, 2, by="dev-data-owner"))


@pytest.mark.parametrize("more", [{"name": ""}, {"name": "   "}, {"name": "x" * 81}, {"spec": "[]"}, {"spec": "{}"},
                                  {"spec": json.dumps({"columns": [], "filters": []})}, {"spec": json.dumps({"columns": "x",
                                  "filters": [], "sort": []})}, {"hash": "abc"}, {"hash": "G" * 64}])
def test_a_version_that_breaks_a_check_is_refused(db_session, more):
    refused(db_session, "ck_saved_query_versions|violates|version", VERSION, **version(db_session, saved(db_session), 1, **more))


def test_a_name_of_80_characters_is_fine(db_session):
    add(db_session, saved(db_session), 1, name="x" * 80)


def test_an_archive_is_the_owners_and_happens_once(db_session):
    q = saved(db_session)
    add(db_session, q, 1)
    refused(db_session, "owner", EVENT, q=q, event="archived", by="someone-else")
    db_session.execute(text(EVENT), {"q": q, "event": "archived", "by": "dev-requester"})
    refused(db_session, "uq_saved_query_events|duplicate|archived", EVENT, q=q, event="archived", by="dev-requester")
    refused(db_session, "ck_saved_query_events|violates|event", EVENT, q=q, event="restored", by="dev-requester")


def test_a_version_cannot_be_added_to_an_archived_query(db_session):
    q = saved(db_session)
    add(db_session, q, 1)
    db_session.execute(text(EVENT), {"q": q, "event": "archived", "by": "dev-requester"})
    refused(db_session, "archived", VERSION, **version(db_session, q, 2))


@pytest.mark.parametrize("table", ["saved_queries", "saved_query_versions", "saved_query_events"])
def test_every_table_is_append_only(db_session, table):
    q = saved(db_session)
    add(db_session, q, 1)
    db_session.execute(text(EVENT), {"q": q, "event": "archived", "by": "dev-requester"})
    refused(db_session, "append-only", f"UPDATE {table} SET created_at = now()")
    refused(db_session, "append-only", f"DELETE FROM {table}")
    refused(db_session, "TRUNCATE refused|cannot truncate a table referenced", f"TRUNCATE {table}")  # (the parent is held by its foreign keys)


def test_the_current_view_shows_the_latest_version_and_whether_it_is_archived(db_session):
    q = saved(db_session)
    add(db_session, q, 1, name="First")
    add(db_session, q, 2, name="Second")
    got = db_session.execute(text("SELECT version, name, archived, owner_id FROM saved_query_current WHERE id = :q"), {"q": q}).one()
    assert tuple(got) == (2, "Second", False, "dev-requester")
    db_session.execute(text(EVENT), {"q": q, "event": "archived", "by": "dev-requester"})
    assert db_session.execute(text("SELECT archived FROM saved_query_current WHERE id = :q"), {"q": q}).scalar_one() is True


def test_a_saved_query_names_no_product_row_so_it_outlives_its_product(db_session):
    fks = db_session.execute(text("SELECT count(*) FROM pg_constraint WHERE conrelid = 'saved_queries'::regclass AND contype = 'f'")).scalar_one()
    assert fks == 0
