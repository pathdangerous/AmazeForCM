"""Phase 7.35, T1 (plan docs/plans/phase-7.35.md): a drop-folder feed's file-name pattern, a person's setting. Tokens {yyyy}
{MM} {dd}, everything else literal and case-insensitive; refused: no date token, a token twice, an unknown token, a folder in
the pattern, a feed that is not a drop folder. Versioned and append-only (migration 0052). No model call."""

from __future__ import annotations

from datetime import date

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from core.repositories.feeds import FeedRepository
from core.steps.file_pattern import (
    FilePatternSaved,
    NoDateToken,
    NotADropFolder,
    PathInPattern,
    PatternUnchanged,
    TokenTwice,
    UnknownToken,
    file_pattern_of,
    set_file_pattern,
)
from ports.connectors.file_pattern import PatternRefused, match, parse_pattern
from tests.conftest import dev_user_for

TEAM = dev_user_for("backend_team")
BBG_ISO = "BBG_SEC_MASTER_{yyyy}{MM}{dd}.csv"
BBG_DMY = "BBG security master {dd}-{MM}-{yyyy}.csv"


# ---------------------------------------------------------------- the pattern itself (no database)


@pytest.mark.parametrize(("pattern", "name", "as_of"), [
    (BBG_ISO, "BBG_SEC_MASTER_20261202.csv", date(2026, 12, 2)),
    (BBG_ISO, "bbg_sec_master_20261202.CSV", date(2026, 12, 2)),  # case-insensitive, the extension included
    (BBG_DMY, "BBG security master 02-12-2026.csv", date(2026, 12, 2)),
    (BBG_DMY, "BBG SECURITY MASTER 31-01-2027.csv", date(2027, 1, 31)),
    # a file Amaze stored itself (an upload): the part after the stamp, the safe name's "_" for a space
    (BBG_DMY, "20261206T081500123456Z_BBG_security_master_02-12-2026.csv", date(2026, 12, 2)),
    (BBG_ISO, "20261206T081500123456Z-1_BBG_SEC_MASTER_20261203.csv", date(2026, 12, 3)),
])
def test_a_matching_name_gives_its_date(pattern, name, as_of):
    assert match(parse_pattern(pattern), name) == as_of


@pytest.mark.parametrize(("pattern", "name"), [
    (BBG_ISO, "BBG_SEC_MASTER_20260230.csv"),  # 30 February: an impossible date never matches
    (BBG_DMY, "BBG security master 31-04-2026.csv"),  # 31 April
    (BBG_ISO, "BBG_SEC_MASTER_20261313.csv"),
    (BBG_ISO, "BBG_SEC_MASTER_20261202.xlsx"),  # another extension
    (BBG_ISO, "BBG_SEC_MASTER_20261202.csv.bak"),  # the whole name must match
    (BBG_ISO, "old_BBG_SEC_MASTER_20261202.csv"),
    (BBG_ISO, "BBG_SEC_MASTER_2026122.csv"),  # a token's digits are exact
    (BBG_DMY, "BBG_security_master_02-12-2026.csv"),  # only a file Amaze stored may have "_" for a space
])
def test_a_name_that_does_not_fit_has_no_date(pattern, name):
    assert match(parse_pattern(pattern), name) is None


@pytest.mark.parametrize(("pattern", "outcome"), [
    ("BBG_SEC_MASTER.csv", "no_date_token"),
    ("BBG_SEC_MASTER_{yyyy}{MM}.csv", "no_date_token"),  # a whole date is needed
    ("BBG_{yyyy}{MM}{dd}_{yyyy}.csv", "token_twice"),
    ("BBG_{yyyy}{MM}{dd}{HH}.csv", "unknown_token"),
    ("BBG_{yyyy}{mm}{dd}.csv", "unknown_token"),  # tokens are case-sensitive: mm is not MM
    ("BBG_{yyyy}{MM}{dd.csv", "unknown_token"),  # a lone brace
    ("BBG_{yyyy}{MM}{dd}}.csv", "unknown_token"),
    ("in/BBG_{yyyy}{MM}{dd}.csv", "path_in_pattern"),
    ("in\\BBG_{yyyy}{MM}{dd}.csv", "path_in_pattern"),
])
def test_a_bad_pattern_is_refused_by_name(pattern, outcome):
    with pytest.raises(PatternRefused) as refused:
        parse_pattern(pattern)
    assert refused.value.outcome == outcome


# ---------------------------------------------------------------- the step


@pytest.fixture
def drop_feed(db_session):
    return FeedRepository(db_session).create_candidate(code="syn_pattern_drop", name="Pattern drop", source_code="syn_pattern_drop",
                                                       connector="dropzone", source_ref="dropzone/syn_pattern_drop").id


def test_valid_patterns_are_saved_as_versions(db_session, drop_feed):
    first = set_file_pattern(db_session, feed_id=drop_feed, pattern=BBG_ISO, user=TEAM)
    assert isinstance(first, FilePatternSaved) and (first.version.version, first.version.pattern) == (1, BBG_ISO)
    second = set_file_pattern(db_session, feed_id=drop_feed, pattern=f"  {BBG_DMY} ", user=TEAM)  # trimmed
    assert (second.version.version, second.version.pattern, second.version.decided_by) == (2, BBG_DMY, TEAM.id)
    same = set_file_pattern(db_session, feed_id=drop_feed, pattern=BBG_DMY, user=TEAM)
    assert isinstance(same, PatternUnchanged)
    cleared = set_file_pattern(db_session, feed_id=drop_feed, pattern=None, user=TEAM)  # back to today's behaviour
    assert (cleared.version.version, cleared.version.pattern) == (3, None)
    shown = file_pattern_of(db_session, drop_feed)
    assert shown.outcome == "file_pattern_shown" and shown.current.version == 3
    assert [(v.version, v.pattern) for v in shown.versions] == [(1, BBG_ISO), (2, BBG_DMY), (3, None)]


def test_no_pattern_first_is_unchanged_and_writes_nothing(db_session, drop_feed):
    assert isinstance(set_file_pattern(db_session, feed_id=drop_feed, pattern="  ", user=TEAM), PatternUnchanged)
    assert file_pattern_of(db_session, drop_feed).current is None


@pytest.mark.parametrize(("pattern", "error"), [
    ("BBG.csv", NoDateToken), ("{yyyy}{MM}{dd}{dd}.csv", TokenTwice), ("{yyyy}{MM}{dd}{x}.csv", UnknownToken),
    ("a/{yyyy}{MM}{dd}.csv", PathInPattern)])
def test_each_refusal_is_typed_and_writes_nothing(db_session, drop_feed, pattern, error):
    with pytest.raises(error) as refused:
        set_file_pattern(db_session, feed_id=drop_feed, pattern=pattern, user=TEAM)
    assert refused.value.outcome == error.outcome
    assert file_pattern_of(db_session, drop_feed).versions == []


def test_a_feed_that_is_not_a_drop_folder_has_no_pattern(db_session):
    feed = FeedRepository(db_session).create_candidate(code="syn_pattern_http", name="Pattern http", source_code="syn_pattern_http",
                                                       connector="local_file", source_ref="files/syn_pattern_http.csv")
    with pytest.raises(NotADropFolder):
        set_file_pattern(db_session, feed_id=feed.id, pattern=BBG_ISO, user=TEAM)


# ---------------------------------------------------------------- the database (migration 0052)

INSERT = "INSERT INTO feed_file_patterns (feed_id, version, pattern, decided_by) VALUES (:f, :v, :p, 'dev-backend-team')"


def refused(session, match_: str, **values):
    with pytest.raises(DBAPIError, match=match_):
        with session.begin_nested():
            session.execute(text(INSERT), values)


def test_the_database_needs_the_next_version_and_a_drop_folder(db_session, drop_feed):
    db_session.execute(text(INSERT), {"f": drop_feed, "v": 1, "p": BBG_ISO})
    refused(db_session, "not the next version", f=drop_feed, v=3, p=BBG_ISO)
    refused(db_session, "not the next version", f=drop_feed, v=1, p=BBG_ISO)
    refused(db_session, "ck_feed_file_patterns_pattern", f=drop_feed, v=2, p="  ")
    other = FeedRepository(db_session).create_candidate(code="syn_pattern_local", name="Pattern local")
    refused(db_session, "not a drop-folder feed", f=other.id, v=1, p=BBG_ISO)


def test_a_pattern_version_is_never_changed_or_deleted(db_session, drop_feed):
    db_session.execute(text(INSERT), {"f": drop_feed, "v": 1, "p": BBG_ISO})
    for sql in ("UPDATE feed_file_patterns SET pattern = 'x{yyyy}{MM}{dd}' WHERE feed_id = :f",
                "DELETE FROM feed_file_patterns WHERE feed_id = :f", "TRUNCATE feed_file_patterns"):
        with pytest.raises(DBAPIError, match="refused"):
            with db_session.begin_nested():
                db_session.execute(text(sql), {"f": drop_feed})


def test_deleting_the_feed_deletes_its_patterns(db_session, drop_feed):
    db_session.execute(text(INSERT), {"f": drop_feed, "v": 1, "p": BBG_ISO})
    counts = db_session.execute(text("SELECT amaze_delete_feed(:f, 'dev-operator', 'test')"), {"f": drop_feed}).scalar_one()
    assert counts["feed_file_patterns"] == 1
    assert db_session.execute(text("SELECT count(*) FROM feed_file_patterns")).scalar_one() == 0


def test_an_as_of_date_is_only_on_a_fetched_file(db_session, drop_feed):
    with pytest.raises(DBAPIError, match="ck_source_fetches_as_of_only_fetched"):
        with db_session.begin_nested():
            db_session.execute(text("INSERT INTO source_fetches (feed_id, outcome, detail, as_of_date) "
                                    "VALUES (:f, 'source_down', 'no file', DATE '2026-12-02')"), {"f": drop_feed})
