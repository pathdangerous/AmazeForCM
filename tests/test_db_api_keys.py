"""Migration 0051 (phase 7.34, T2; plan docs/plans/phase-7.34.md, section 3): API keys of saved queries. api_keys and api_key_events
are append-only; a key is its saved query owner's, never on an archived saved query; only the owner writes its events, `revoked`
follows `created`, each once. A query_runs row that names a key is a json, csv or txt delivery of a saved query."""

from __future__ import annotations

import json
import uuid

import pytest
from sqlalchemy import text

from tests.test_db_onboarding_guards import refused
from tests.test_db_saved_queries import EVENT, add, saved

KEY = "INSERT INTO api_keys (owner_id, saved_query_id, label, key_hash) VALUES (:owner, :q, :label, :hash) RETURNING id"
KEY_EVENT = "INSERT INTO api_key_events (api_key_id, event, by) VALUES (:k, :event, :by) RETURNING id"
RUN = ("INSERT INTO query_runs (user_id, product_id, product_code, load_id, kind, spec, spec_hash, saved_query_id, "
       "saved_query_version, api_key_id, rows_matched, rows_returned, ms) VALUES ('dev-requester', gen_random_uuid(), 'syn_x', "
       "gen_random_uuid(), :kind, CAST(:spec AS jsonb), :hash, :q, :v, :k, 1, 1, 1)")


def query(session) -> str:
    q = saved(session)
    add(session, q, 1)
    return q


def key(session, q, *, owner="dev-requester", label="API key", hash=None) -> str:
    return session.execute(text(KEY), {"owner": owner, "q": q, "label": label, "hash": hash or uuid.uuid4().hex * 2}).scalar_one()


def event(session, k, name, by="dev-requester"):
    return session.execute(text(KEY_EVENT), {"k": k, "event": name, "by": by}).scalar_one()


def test_a_key_is_created_then_revoked_and_the_view_says_so(db_session):
    k = key(db_session, query(db_session))
    event(db_session, k, "created")
    assert db_session.execute(text("SELECT revoked FROM api_key_current WHERE id = :k"), {"k": k}).scalar_one() is False
    event(db_session, k, "revoked")
    row = db_session.execute(text("SELECT revoked, revoked_at IS NOT NULL FROM api_key_current WHERE id = :k"), {"k": k}).one()
    assert tuple(row) == (True, True)


def test_a_key_is_the_saved_query_owners_only(db_session):
    q = query(db_session)
    refused(db_session, "owner", KEY, owner="dev-data-owner", q=q, label="x", hash="a" * 64)


def test_no_key_on_an_archived_saved_query(db_session):
    q = query(db_session)
    db_session.execute(text(EVENT), {"q": q, "event": "archived", "by": "dev-requester"})
    refused(db_session, "archived", KEY, owner="dev-requester", q=q, label="x", hash="a" * 64)


@pytest.mark.parametrize("label, hash, match", [
    ("", "a" * 64, "label"), ("x" * 81, "a" * 64, "label"), ("ok", "A" * 64, "key_hash"), ("ok", "a" * 63, "key_hash")])
def test_a_key_has_a_label_and_a_sha256_hex_hash(db_session, label, hash, match):
    refused(db_session, match, KEY, owner="dev-requester", q=query(db_session), label=label, hash=hash)


def test_a_hash_is_unique(db_session):
    q = query(db_session)
    key(db_session, q, hash="b" * 64)
    refused(db_session, "uq_api_keys_key_hash|duplicate", KEY, owner="dev-requester", q=q, label="x", hash="b" * 64)


def test_only_the_owner_writes_an_event_revoked_follows_created_and_each_is_once(db_session):
    k = key(db_session, query(db_session))
    refused(db_session, "created", KEY_EVENT, k=k, event="revoked", by="dev-requester")
    refused(db_session, "owner", KEY_EVENT, k=k, event="created", by="dev-data-owner")
    event(db_session, k, "created")
    refused(db_session, "uq_api_key_events|duplicate", KEY_EVENT, k=k, event="created", by="dev-requester")
    event(db_session, k, "revoked")
    refused(db_session, "uq_api_key_events|duplicate", KEY_EVENT, k=k, event="revoked", by="dev-requester")
    refused(db_session, "ck_api_key_events_event", KEY_EVENT, k=k, event="renamed", by="dev-requester")


@pytest.mark.parametrize("sql", ["UPDATE api_keys SET label = 'x'", "DELETE FROM api_keys", "TRUNCATE api_keys CASCADE",
                                 "UPDATE api_key_events SET by = 'x'", "DELETE FROM api_key_events", "TRUNCATE api_key_events"])
def test_keys_and_their_events_are_append_only(db_session, sql):
    k = key(db_session, query(db_session))
    event(db_session, k, "created")
    refused(db_session, "append-only|not allowed|refuse", sql)


def test_a_run_that_names_a_key_is_a_json_csv_or_txt_delivery_of_a_saved_query(db_session):
    q = query(db_session)
    k = key(db_session, q)
    spec = json.dumps({"columns": ["volume"], "filters": [], "sort": []})
    for kind in ("json", "csv", "txt"):
        db_session.execute(text(RUN), {"kind": kind, "spec": spec, "hash": "c" * 64, "q": q, "v": 1, "k": k})
    refused(db_session, "ck_query_runs_api_key", RUN, kind="xlsx", spec=spec, hash="c" * 64, q=q, v=1, k=k)
    refused(db_session, "ck_query_runs_api_key", RUN, kind="view", spec=spec, hash="c" * 64, q=q, v=1, k=k)
    refused(db_session, "ck_query_runs_api_key", RUN, kind="json", spec=spec, hash="c" * 64, q=None, v=None, k=k)
