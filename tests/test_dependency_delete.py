"""Phase 7.32a (plan docs/plans/phase-7.32a.md, assumptions 2 and 16): deleting a feed removes its own dependency rows (its
versions, waits and closures), and a feed that another feed's current version names is not deleted: the step answers the typed
has_dependents naming them, and amaze_delete_feed() (migration 0049) refuses too."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from core.repositories.dependencies import DependencyRepository
from core.repositories.errors import HasDependents
from core.repositories.feeds import FeedRepository
from core.steps.dependencies import set_dependencies
from core.steps.feed_lifecycle import delete_feed
from ports.identity.dev import DevIdentity
from ports.notify.inapp import InAppNotifier
from ports.storage.local import LocalBlobStore
from tests.onboarded import registered_feed

TEAM = DevIdentity().get_user("dev-backend-team")
OWNER = DevIdentity().get_user("dev-data-owner")
REASON = "Synthetic: the demo is over."


def a_feed(session, code: str):
    feed = FeedRepository(session).create_candidate(code=code, name=code)
    registered_feed(session, feed.id)
    return feed.id


def rows(session, table: str, feed) -> int:
    return session.execute(text(f"SELECT count(*) FROM {table} WHERE feed_id = :f"), {"f": feed}).scalar_one()


def step_delete(session, feed, tmp_path):
    return delete_feed(session, feed_id=feed, user=OWNER, reason=REASON, blob_store=LocalBlobStore(tmp_path / "blob"),
                       dropzone_root=None, notifier=InAppNotifier(session))


def test_deleting_the_dependent_feed_removes_its_versions_waits_and_closures(db_session, tmp_path):
    a, b = a_feed(db_session, "syn_dd_a"), a_feed(db_session, "syn_dd_b")
    set_dependencies(db_session, feed_id=b, depends_on=[a], user=TEAM)
    repo = DependencyRepository(db_session)
    at = datetime(2026, 12, 1, 7, 0, tzinfo=UTC)
    wait = repo.add_wait(feed_id=b, business_date=at.date(), waiting_on=[a], at=at)
    repo.close_wait(wait, reason="business_date_over", detail="Synthetic.", at=at)
    done = step_delete(db_session, b, tmp_path)
    assert (done.rows_deleted["feed_dependencies"], done.rows_deleted["dependency_waits"],
            done.rows_deleted["dependency_wait_closures"]) == (1, 1, 1)
    assert [rows(db_session, t, b) for t in ("feed_dependencies", "dependency_waits", "dependency_wait_closures")] == [0, 0, 0]
    step_delete(db_session, a, tmp_path)  # nothing depends on A any more


def test_a_feed_others_depend_on_is_not_deleted_and_the_answer_names_them(db_session, tmp_path):
    a, b, c = a_feed(db_session, "syn_dd_a2"), a_feed(db_session, "syn_dd_b2"), a_feed(db_session, "syn_dd_c2")
    set_dependencies(db_session, feed_id=b, depends_on=[a], user=TEAM)
    set_dependencies(db_session, feed_id=c, depends_on=[a], user=TEAM)
    with pytest.raises(HasDependents) as refused:
        step_delete(db_session, a, tmp_path)
    assert refused.value.outcome == "has_dependents" and refused.value.dependents == ["syn_dd_b2", "syn_dd_c2"]
    assert "syn_dd_b2" in str(refused.value)
    with pytest.raises(DBAPIError, match="depend on it"):  # the database refuses too: nothing works around it
        with db_session.begin_nested():
            db_session.execute(text("SELECT amaze_delete_feed(:f, 'dev-data-owner', 'x')"), {"f": a})
    set_dependencies(db_session, feed_id=b, depends_on=[], user=TEAM)  # only the current version counts
    set_dependencies(db_session, feed_id=c, depends_on=[], user=TEAM)
    step_delete(db_session, a, tmp_path)
