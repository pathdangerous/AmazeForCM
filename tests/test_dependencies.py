"""Phase 7.32a, T1 (plan docs/plans/phase-7.32a.md, assumptions 1 to 4): a feed's dependencies are a person's setting, versioned
and append-only (migration 0049). The database refuses a version that is not the next one, the feed itself, a feed that is not
registered and a cycle at any depth; the step names each refusal first (dependency_cycle, not_registered, self_dependency)."""

from __future__ import annotations

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from core.repositories.feeds import FeedRepository
from core.steps.dependencies import (DependencyCycle, NotRegistered, SelfDependency, dependencies_of,
                                     set_dependencies)
from ports.identity.dev import DevIdentity
from tests.onboarded import registered_feed

INSERT = "INSERT INTO feed_dependencies (feed_id, version, depends_on, decided_by) VALUES (:f, :v, :d, 'dev-backend-team')"
TEAM = DevIdentity().get_user("dev-backend-team")


def a_feed(session, code: str, *, registered: bool = True):
    feed = FeedRepository(session).create_candidate(code=code, name=code)
    if registered:
        registered_feed(session, feed.id)
    return feed.id


@pytest.fixture
def feeds(db_session):
    return [a_feed(db_session, f"syn_dep_{n}") for n in ("a", "b", "c")]


def insert(session, feed, version, depends_on):
    session.execute(text(INSERT), {"f": feed, "v": version, "d": list(depends_on)})


def refused(session, match: str, fn):
    with pytest.raises(DBAPIError, match=match):
        with session.begin_nested():
            fn()


# ---------------------------------------------------------------- the database


def test_the_version_is_the_previous_plus_1(db_session, feeds):
    a, b, _c = feeds
    refused(db_session, "not the next version", lambda: insert(db_session, b, 2, [a]))
    insert(db_session, b, 1, [a])
    refused(db_session, "not the next version", lambda: insert(db_session, b, 1, []))
    insert(db_session, b, 2, [])  # an empty list is a version: no dependencies


def test_the_database_refuses_self_twice_unregistered_and_cycles(db_session, feeds):
    a, b, c = feeds
    candidate = a_feed(db_session, "syn_dep_candidate", registered=False)
    refused(db_session, "itself", lambda: insert(db_session, a, 1, [a]))
    refused(db_session, "twice", lambda: insert(db_session, a, 1, [b, b]))
    refused(db_session, "not a registered feed", lambda: insert(db_session, a, 1, [candidate]))
    insert(db_session, a, 1, [b])  # a on b
    refused(db_session, "cycle", lambda: insert(db_session, b, 1, [a]))  # b on a: a cycle of 2
    insert(db_session, b, 1, [c])  # a on b on c
    refused(db_session, "cycle", lambda: insert(db_session, c, 1, [a]))  # c on a: a cycle of 3


def test_the_rows_are_append_only(db_session, feeds):
    a, b, _c = feeds
    insert(db_session, b, 1, [a])
    refused(db_session, "append-only", lambda: db_session.execute(text("UPDATE feed_dependencies SET version = 5")))
    refused(db_session, "append-only", lambda: db_session.execute(text("DELETE FROM feed_dependencies")))


# ---------------------------------------------------------------- the step


def test_the_step_names_a_cycle_of_2_and_of_3(db_session, feeds):
    a, b, c = feeds
    set_dependencies(db_session, feed_id=a, depends_on=[b], user=TEAM)
    with pytest.raises(DependencyCycle, match="syn_dep_a"):
        set_dependencies(db_session, feed_id=b, depends_on=[a], user=TEAM)
    set_dependencies(db_session, feed_id=b, depends_on=[c], user=TEAM)
    with pytest.raises(DependencyCycle) as cycle:
        set_dependencies(db_session, feed_id=c, depends_on=[a], user=TEAM)
    assert cycle.value.outcome == "dependency_cycle" and "syn_dep_c" in str(cycle.value)


def test_the_step_refuses_self_and_an_unregistered_feed(db_session, feeds):
    a, _b, _c = feeds
    candidate = a_feed(db_session, "syn_dep_cand2", registered=False)
    with pytest.raises(SelfDependency) as self_:
        set_dependencies(db_session, feed_id=a, depends_on=[a], user=TEAM)
    assert self_.value.outcome == "self_dependency"
    with pytest.raises(NotRegistered) as not_reg:
        set_dependencies(db_session, feed_id=a, depends_on=[candidate], user=TEAM)
    assert not_reg.value.outcome == "not_registered" and "syn_dep_cand2" in str(not_reg.value)


def test_an_edit_is_the_next_version_and_both_are_shown(db_session, feeds):
    a, b, c = feeds
    first = set_dependencies(db_session, feed_id=c, depends_on=[a], user=TEAM)
    second = set_dependencies(db_session, feed_id=c, depends_on=[a, b], user=TEAM)
    assert (first.outcome, first.version.version, second.version.version) == ("dependencies_saved", 1, 2)
    shown = dependencies_of(db_session, c)
    assert shown.outcome == "dependencies_shown"
    assert [d.code for d in shown.current.depends_on] == ["syn_dep_a", "syn_dep_b"]
    assert [v.version for v in shown.versions] == [1, 2] and shown.open_wait is None
    assert [d.code for d in dependencies_of(db_session, a).dependents] == ["syn_dep_c"]  # A's page: who depends on it
    assert {d.code for d in shown.choices} >= {"syn_dep_a", "syn_dep_b"} and "syn_dep_c" not in {d.code for d in shown.choices}
