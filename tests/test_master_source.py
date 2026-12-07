"""Phase 7.37a, T2 (plan docs/plans/phase-7.37a.md, A16, A17): a feed marked as a master source, a person's setting (backend
team). Kind security_master, provider bloomberg; versioned and append-only (migration 0055); one current source per kind
and provider (typed master_source_exists). No model call."""

from __future__ import annotations

import pytest
from pydantic import ValidationError
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from core.domain.master_source import MasterSourceInput
from core.repositories.feeds import FeedRepository
from core.steps.master_source import (
    MasterSourceExists,
    MasterSourceSaved,
    MasterSourceUnchanged,
    master_source_of,
    set_master_source,
)
from tests.conftest import dev_user_for

TEAM = dev_user_for("backend_team")
BBG = {"kind": "security_master", "provider": "bloomberg"}
NONE = {"kind": None, "provider": None}


@pytest.fixture
def feed(db_session):
    return FeedRepository(db_session).create_candidate(code="syn_master_one", name="Master one").id


@pytest.fixture
def other(db_session):
    return FeedRepository(db_session).create_candidate(code="syn_master_two", name="Master two").id


# ---------------------------------------------------------------- the step


def test_marking_and_clearing_are_versions(db_session, feed):
    first = set_master_source(db_session, feed_id=feed, **BBG, user=TEAM)
    assert isinstance(first, MasterSourceSaved) and first.outcome == "master_source_saved"
    assert (first.version.version, first.version.kind, first.version.provider, first.version.decided_by) == (
        1, "security_master", "bloomberg", TEAM.id)
    same = set_master_source(db_session, feed_id=feed, **BBG, user=TEAM)
    assert isinstance(same, MasterSourceUnchanged) and same.outcome == "master_source_unchanged"
    cleared = set_master_source(db_session, feed_id=feed, **NONE, user=TEAM)
    assert (cleared.version.version, cleared.version.kind) == (2, None)
    shown = master_source_of(db_session, feed)
    assert shown.outcome == "master_source_shown" and shown.current.version == 2
    assert [(v.version, v.kind, v.provider) for v in shown.versions] == [(1, "security_master", "bloomberg"), (2, None, None)]


def test_clearing_a_feed_that_never_was_a_source_writes_nothing(db_session, feed):
    assert isinstance(set_master_source(db_session, feed_id=feed, **NONE, user=TEAM), MasterSourceUnchanged)
    assert master_source_of(db_session, feed).versions == []


def test_a_second_bloomberg_security_master_source_is_refused_by_name(db_session, feed, other):
    set_master_source(db_session, feed_id=feed, **BBG, user=TEAM)
    with pytest.raises(MasterSourceExists) as refused:
        set_master_source(db_session, feed_id=other, **BBG, user=TEAM)
    assert refused.value.outcome == "master_source_exists" and "syn_master_one" in str(refused.value)
    assert master_source_of(db_session, other).versions == []
    set_master_source(db_session, feed_id=feed, **NONE, user=TEAM)  # the first stops being the source
    assert isinstance(set_master_source(db_session, feed_id=other, **BBG, user=TEAM), MasterSourceSaved)


@pytest.mark.parametrize("body", [{"kind": "security_master", "provider": None}, {"kind": None, "provider": "bloomberg"},
                                  {"kind": "fund_master", "provider": "bloomberg"},
                                  {"kind": "security_master", "provider": "factset"}])  # 7.37c: refinitiv is known
def test_kind_and_provider_are_both_known_or_both_empty(body):
    with pytest.raises(ValidationError):
        MasterSourceInput(**body)


# ---------------------------------------------------------------- the database (migration 0055)

INSERT = ("INSERT INTO feed_master_sources (feed_id, version, kind, provider, decided_by) "
          "VALUES (:f, :v, :k, :p, 'dev-backend-team')")


def refused(session, match_: str, **values):
    with pytest.raises(DBAPIError, match=match_):
        with session.begin_nested():
            session.execute(text(INSERT), values)


def test_the_database_needs_the_next_version_and_one_current_source(db_session, feed, other):
    db_session.execute(text(INSERT), {"f": feed, "v": 1, "k": "security_master", "p": "bloomberg"})
    refused(db_session, "not the next version", f=feed, v=3, k=None, p=None)
    refused(db_session, "not the next version", f=feed, v=1, k=None, p=None)
    refused(db_session, "already the current", f=other, v=1, k="security_master", p="bloomberg")
    refused(db_session, "ck_feed_master_sources_kind_and_provider", f=other, v=1, k="security_master", p=None)
    refused(db_session, "ck_feed_master_sources_kind_and_provider", f=other, v=1, k="fund_master", p="bloomberg")
    db_session.execute(text(INSERT), {"f": feed, "v": 2, "k": None, "p": None})
    db_session.execute(text(INSERT), {"f": other, "v": 1, "k": "security_master", "p": "bloomberg"})  # now free


def test_a_master_source_version_is_never_changed_or_deleted(db_session, feed):
    db_session.execute(text(INSERT), {"f": feed, "v": 1, "k": "security_master", "p": "bloomberg"})
    for sql in ("UPDATE feed_master_sources SET kind = NULL, provider = NULL WHERE feed_id = :f",
                "DELETE FROM feed_master_sources WHERE feed_id = :f", "TRUNCATE feed_master_sources"):
        with pytest.raises(DBAPIError, match="refused"):
            with db_session.begin_nested():
                db_session.execute(text(sql), {"f": feed})


def test_deleting_the_feed_deletes_its_master_source_versions(db_session, feed):
    db_session.execute(text(INSERT), {"f": feed, "v": 1, "k": "security_master", "p": "bloomberg"})
    counts = db_session.execute(text("SELECT amaze_delete_feed(:f, 'dev-operator', 'test')"), {"f": feed}).scalar_one()
    assert counts["feed_master_sources"] == 1
    assert db_session.execute(text("SELECT count(*) FROM feed_master_sources")).scalar_one() == 0
