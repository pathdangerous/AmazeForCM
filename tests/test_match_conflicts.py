"""Phase 7.37b, T3 (plan A11 to A15): a person decides each match conflict, once. Same as <internal ID> masters the record
into that security (its identifiers join the cross-reference); New security gives it a new internal ID. Decisions are
append-only (migration 0056). No model call."""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from core.repositories.errors import ConflictAlreadyDecided, ConflictNotFound
from core.steps.match_conflicts import ChoiceNotOffered, conflicts_list, decide_conflict
from core.steps.masters_page import security_detail
from tests.conftest import dev_user_for
from tests.test_master_matching import NEW_FIGI, internal_of, listing, scalar, v
from tests.test_mastering import files, master, source  # noqa: F401 (fixtures)

TEAM = dev_user_for("backend_team")


@pytest.fixture
def torn(db_session, source, files):  # noqa: F811
    """Five securities, then a load whose sixth record has the ISIN and MIC of the first and the SEDOL1 of the second."""
    five = files["v1"][:5]
    master(db_session, source, five)
    record = listing(five[0], ID_BB_GLOBAL=NEW_FIGI, ID_SEDOL1=five[1][v("ID_SEDOL1")], ID_CUSIP="037833100")
    load, _ = master(db_session, source, [*five, record])
    conflict = db_session.execute(text("SELECT id FROM match_conflicts")).scalar_one()
    return conflict, internal_of(db_session, five[0]), internal_of(db_session, five[1]), load


def test_the_list_shows_each_open_conflict_with_what_each_identifier_named(db_session, torn):
    conflict, a, b, load = torn
    listed = conflicts_list(db_session, status="open")
    assert listed.outcome == "conflicts_listed" and listed.open == 1 and [c.id for c in listed.conflicts] == [conflict]
    shown = listed.conflicts[0]
    assert (shown.load_id, shown.provider_id, shown.new_allowed, shown.decision) == (load.id, NEW_FIGI, True, None)
    assert [o.internal_id for o in shown.options] == sorted([a, b]) and all(o.name for o in shown.options)
    assert {p["step"]: p["internal_ids"] for p in shown.pointed}["isin_mic"] == [a]
    assert shown.record["ID_BB_GLOBAL"] == NEW_FIGI  # the record, by Bloomberg mnemonic
    assert conflicts_list(db_session, status="decided").conflicts == []


def test_same_as_masters_the_record_into_that_security_and_its_page_shows_the_decision(db_session, torn):
    conflict, a, b, load = torn
    decided = decide_conflict(db_session, conflict_id=conflict, decision="same_as", internal_id=a, user=TEAM)
    assert (decided.outcome, decided.decision, decided.internal_id) == ("conflict_decided", "same_as", a)
    figis = db_session.execute(text("SELECT value FROM security_xref WHERE internal_id = :i AND id_type = 'ID_BB_GLOBAL' "
                                    "ORDER BY created_at"), {"i": a}).scalars().all()
    assert figis[-1] == NEW_FIGI
    assert scalar(db_session, "SELECT count(*) FROM securities") == 5
    shown = security_detail(db_session, a)
    assert [(d.conflict_id, d.decision, d.decided_by, d.load_id) for d in shown.decisions] == [
        (conflict, "same_as", TEAM.id, load.id)]
    listed = conflicts_list(db_session, status="decided").conflicts
    assert [(c.id, c.decision.decision, c.decision.internal_id) for c in listed] == [(conflict, "same_as", a)]
    assert conflicts_list(db_session, status="open").open == 0


def test_new_security_gives_the_record_a_new_internal_id(db_session, torn):
    conflict, a, b, _ = torn
    decided = decide_conflict(db_session, conflict_id=conflict, decision="new_security", internal_id=None, user=TEAM)
    assert decided.internal_id not in (a, b)
    assert scalar(db_session, "SELECT internal_id FROM securities WHERE provider_id = :f", f=NEW_FIGI) == decided.internal_id
    assert scalar(db_session, "SELECT count(*) FROM security_master WHERE internal_id = :i", i=decided.internal_id) == 1


def test_a_conflict_is_decided_once(db_session, torn):
    conflict, a, _, _ = torn
    decide_conflict(db_session, conflict_id=conflict, decision="same_as", internal_id=a, user=TEAM)
    with pytest.raises(ConflictAlreadyDecided) as twice:
        decide_conflict(db_session, conflict_id=conflict, decision="new_security", internal_id=None, user=TEAM)
    assert twice.value.outcome == "conflict_already_decided"


def test_a_choice_the_conflict_did_not_offer_is_refused(db_session, source, files, torn):  # noqa: F811
    conflict, a, b, _ = torn
    other = internal_of(db_session, files["v1"][2])
    with pytest.raises(ChoiceNotOffered) as refused:
        decide_conflict(db_session, conflict_id=conflict, decision="same_as", internal_id=other, user=TEAM)
    assert refused.value.outcome == "choice_not_offered"
    with pytest.raises(ConflictNotFound):
        decide_conflict(db_session, conflict_id=uuid.uuid4(), decision="same_as", internal_id=a, user=TEAM)


def test_new_security_is_not_offered_when_the_records_figi_already_is_a_security(db_session, source, files):  # noqa: F811
    five = files["v1"][:5]
    master(db_session, source, five)
    record = listing(five[0], ID_SEDOL1=five[1][v("ID_SEDOL1")])  # row 0's own FIGI, row 1's SEDOL1
    master(db_session, source, [record, *five[1:]])
    conflict, new_allowed = db_session.execute(text("SELECT id, new_allowed FROM match_conflicts")).one()
    assert new_allowed is False
    with pytest.raises(ChoiceNotOffered):
        decide_conflict(db_session, conflict_id=conflict, decision="new_security", internal_id=None, user=TEAM)


# ---------------------------------------------------------------- the database (migration 0056)


def test_the_database_checks_the_choice_and_one_decision(db_session, source, torn, files):  # noqa: F811
    conflict, a, _, _ = torn
    insert = ("INSERT INTO match_conflict_decisions (conflict_id, feed_id, decision, internal_id, decided_by) "
              "VALUES (:c, :f, :d, :i, 'dev-backend-team')")
    other = internal_of(db_session, files["v1"][2])
    for decision, internal_id, words in (("same_as", other, "not a choice"), ("new_security", a, "not a choice")):
        with pytest.raises(DBAPIError, match=words):
            with db_session.begin_nested():
                db_session.execute(text(insert), {"c": conflict, "f": source, "d": decision, "i": internal_id})
    db_session.execute(text(insert), {"c": conflict, "f": source, "d": "same_as", "i": a})
    with pytest.raises(DBAPIError, match="uq_match_conflict_decisions_conflict_id"):
        with db_session.begin_nested():
            db_session.execute(text(insert), {"c": conflict, "f": source, "d": "same_as", "i": a})


@pytest.mark.parametrize("table", ["match_conflicts", "match_conflict_decisions"])
def test_conflicts_and_decisions_are_append_only(db_session, torn, table):
    conflict, a, _, _ = torn
    decide_conflict(db_session, conflict_id=conflict, decision="same_as", internal_id=a, user=TEAM)
    for sql in (f"UPDATE {table} SET created_at = created_at", f"DELETE FROM {table}", f"TRUNCATE {table} CASCADE"):
        with pytest.raises(DBAPIError, match="refused"):
            with db_session.begin_nested():
                db_session.execute(text(sql))


def test_deleting_the_feed_deletes_its_conflicts_and_decisions(db_session, source, torn):
    conflict, a, _, _ = torn
    decide_conflict(db_session, conflict_id=conflict, decision="same_as", internal_id=a, user=TEAM)
    counts = db_session.execute(text("SELECT amaze_delete_feed(:f, 'dev-operator', 'test')"), {"f": source}).scalar_one()
    assert (counts["match_conflicts"], counts["match_conflict_decisions"]) == (1, 1)
    assert scalar(db_session, "SELECT count(*) FROM match_conflicts") == 0
