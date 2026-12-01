"""Phase 7.28b: the facts the feed page's "!" marks lacked (plan: the owner's brief). Read only; no migration, no model call.

The page answer now says: who asked for each pending mapping, the feed's pending glossary proposals, whether a stored file
waits to be loaded (the drop folder is read through the drop-folder connector, with no database connection held), what waits
on each role across ALL the feed's held loads, and how many open defects of the feed each person has.
"""

from __future__ import annotations

import os
import time
from datetime import datetime, timedelta

from core.domain.mapping import MappingProposalPayload
from core.repositories.feeds import FeedRepository
from core.repositories.proposals import ProposalRepository
from core.repositories.source_fetches import SourceFetchRepository
from core.steps.exceptions import add_manual_fix, decide_exception_fixes
from core.steps.feed_page import feed_page, stored_file_check, stored_file_waiting
from ports.config import Settings
from ports.connectors.catalogue import SourceCatalogue
from ports.connectors.dropzone import write_to_dropzone
from tests.configured import VOLUME_RULE, alias, glossary_proposal, mapping_proposal, new_element, volume_csv
from tests.conftest import dev_user_for
from tests.onboarded import registered_feed
from tests.test_defects_steps import assign, make, move
from tests.test_exception_rerun import group_of, template  # noqa: F401 (template is an autouse fixture)
from tests.test_exceptions_view import deliver, world  # noqa: F401 (world is a fixture)

MANAGER, OWNER, STEWARD = (dev_user_for("exception_manager"), dev_user_for("data_owner"), dev_user_for("data_steward"))


def page_of(session, feed_id):
    settings = Settings(_env_file=None)
    catalogue = SourceCatalogue.load(settings.source_catalogue, settings.allowed_source_hosts())
    return feed_page(session, FeedRepository(session).get(feed_id), catalogue)


# ---------------------------------------------------------------- 1. who asked for a mapping


def test_a_pending_mapping_says_who_asked_for_it(db_session):
    feed = FeedRepository(db_session).create_candidate(code="syn_wait_map", name="Wait map")
    registered_feed(db_session, feed.id)
    body = MappingProposalPayload(source_field="qty", column_type=None, candidates=["volume"], recommended="volume",
                                  reason="Sam asked for a glossary element for this column.")
    ProposalRepository(db_session).create_manual(kind="mapping", payload=body.model_dump(mode="json"), feed_id=feed.id,
                                                 required_approver_roles=["data_steward"], author=STEWARD.id)
    asked = page_of(db_session, feed.id).columns[0].pending
    assert (asked.origin, asked.requested_by) == ("manual", STEWARD.id)


def test_a_mapping_the_agent_proposed_has_no_requester(db_session):
    feed = FeedRepository(db_session).create_candidate(code="syn_wait_agent", name="Wait agent")
    registered_feed(db_session, feed.id)
    mapping_proposal(db_session, feed.id, "qty", ["volume"])
    asked = page_of(db_session, feed.id).columns[0].pending
    assert (asked.origin, asked.requested_by) == ("agent", None)


# ---------------------------------------------------------------- 2. pending glossary proposals


def test_the_feed_lists_its_pending_glossary_proposals_until_they_are_decided(db_session):
    feed = FeedRepository(db_session).create_candidate(code="syn_wait_glossary", name="Wait glossary")
    registered_feed(db_session, feed.id)
    other = FeedRepository(db_session).create_candidate(code="syn_wait_other", name="Wait other")
    registered_feed(db_session, other.id)
    waiting = glossary_proposal(db_session, [new_element("coupon_rate")], feed_id=feed.id, column="coupon")
    glossary_proposal(db_session, [new_element("maturity")], feed_id=other.id, column="maturity")  # another feed's
    decided = glossary_proposal(db_session, [alias("volume", "qty_traded")], feed_id=feed.id, column="qty_traded",
                                decision="rejected")
    pending = page_of(db_session, feed.id).pending_glossary
    assert [(p.proposal_id, p.column, p.required_approver_roles, p.decisions) for p in pending] == [
        (waiting.id, "coupon", ["glossary_owner"], [])]
    assert decided.id not in {p.proposal_id for p in pending}


# ---------------------------------------------------------------- 3. a stored file waits


def test_a_stored_file_waits_when_it_is_newer_than_the_latest_fetch(db_session, tmp_path):
    root = tmp_path / "drop"
    feed = FeedRepository(db_session).create_candidate(code="syn_wait_file", name="Wait file", source_code="syn_wait_file",
                                                       connector="dropzone", source_ref="dropzone/syn_wait_file")
    first = SourceFetchRepository(db_session).record(feed_id=feed.id, outcome="fetched", blob_ref="raw/a.csv", size_bytes=5)
    assert stored_file_waiting(root, stored_file_check(db_session, feed)) is False  # no folder yet

    write_to_dropzone(root, feed.code, "v1.csv", b"a\n1\n")  # the upload's own copy, written just after its fetch row
    assert stored_file_waiting(root, stored_file_check(db_session, feed)) is False

    def written_at(name: str, moment: datetime) -> None:
        os.utime(root / feed.code / name, ns=(int(moment.timestamp() * 1e9), int(moment.timestamp() * 1e9)))

    written_at(write_to_dropzone(root, feed.code, "v2.csv", b"a\n2\n"), first.created_at + timedelta(milliseconds=5))  # a re-upload
    assert stored_file_waiting(root, stored_file_check(db_session, feed)) is True

    time.sleep(0.05)
    loaded = SourceFetchRepository(db_session).record(feed_id=feed.id, outcome="fetched", blob_ref="raw/b.csv", size_bytes=5)
    assert stored_file_waiting(root, stored_file_check(db_session, feed)) is False  # Load now read it

    written_at(write_to_dropzone(root, feed.code, "v3.csv", b"a\n3\n"), loaded.created_at + timedelta(milliseconds=5))
    assert stored_file_waiting(root, stored_file_check(db_session, feed)) is True


def test_a_first_file_that_arrives_after_the_source_was_down_waits(db_session, tmp_path):
    root = tmp_path / "drop"
    feed = FeedRepository(db_session).create_candidate(code="syn_wait_down", name="Wait down", source_code="syn_wait_down",
                                                       connector="dropzone", source_ref="dropzone/syn_wait_down")
    down = SourceFetchRepository(db_session).record(feed_id=feed.id, outcome="source_down", detail="no file in the drop folder")
    name = write_to_dropzone(root, feed.code, "first.csv", b"a\n1\n")
    later = down.created_at + timedelta(seconds=5)
    os.utime(root / feed.code / name, (later.timestamp(), later.timestamp()))
    assert stored_file_waiting(root, stored_file_check(db_session, feed)) is True


def test_a_feed_with_no_drop_folder_has_no_file_waiting(db_session, tmp_path):
    feed = FeedRepository(db_session).create_candidate(code="syn_wait_local", name="Wait local", source_code="syn_wait_local",
                                                       connector="local_file", source_ref="files/syn_wait_local.csv")
    assert stored_file_check(db_session, feed) is None
    assert stored_file_waiting(tmp_path, None) is False


# ---------------------------------------------------------------- 4. what waits on each role, across every held load


def test_the_waits_cover_every_held_load_by_role_and_say_who_decided_earlier_steps(world):
    first = deliver(world, volume_csv(10, 2))
    second = deliver(world, volume_csv(12, 3))
    assert (first.status, second.status) == ("held", "held")

    def waits():
        return [(w.role, w.person, w.decided_by, w.groups) for w in page_of(world.session, world.feed).exception_waits]

    assert waits() == [("exception_manager", None, [], 2)]  # one open group in each load

    key = group_of(world, first.id, VOLUME_RULE).group_key
    add_manual_fix(world.session, load_id=first.id, group_key=key, action="waive", reason="Real values.", user=MANAGER)
    assert waits() == [("exception_manager", None, [], 2)]  # the fix waits for the manager's step; the other load is open

    decide_exception_fixes(world.session, load_id=first.id, group_keys=[key], user=MANAGER, decision="approved")
    assert sorted(waits()) == [("data_owner", OWNER.id, [MANAGER.id], 1), ("exception_manager", None, [], 1)]

    decide_exception_fixes(world.session, load_id=first.id, group_keys=[key], user=OWNER, decision="approved")
    assert waits() == [("exception_manager", None, [], 1)]  # only the second load's open group is left


def test_a_feed_with_no_held_load_has_no_waits(world):
    deliver(world, volume_csv(10, 0))
    assert page_of(world.session, world.feed).exception_waits == []


# ---------------------------------------------------------------- 5. open defects by assignee


def test_the_open_defects_of_the_feed_are_counted_by_assignee(world):
    defect = make(world).defect
    assert page_of(world.session, world.feed).open_defects_by_assignee == {}  # raised, not assigned

    assign(world, defect, to=MANAGER.id)
    assert page_of(world.session, world.feed).open_defects_by_assignee == {MANAGER.id: 1}

    for to in ("in_progress", "fixed", "verified"):
        move(world, defect, to)
    assert page_of(world.session, world.feed).open_defects_by_assignee == {MANAGER.id: 1}  # fixed and verified are still open
    move(world, defect, "closed")
    assert page_of(world.session, world.feed).open_defects_by_assignee == {}  # closed: no longer open


def test_a_defect_of_another_feed_is_not_counted(world, db_session):
    other = FeedRepository(db_session).create_candidate(code="syn_other_defects", name="Other")
    assign(world, make(world).defect, to=MANAGER.id)
    assert page_of(world.session, other.id).open_defects_by_assignee == {}
