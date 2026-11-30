"""Migration 0042 (phase 7.25, T1; plan docs/plans/phase-7.25.md, sections 1 and 4): defects, defect_events and defect_dismissals
are append-only; the lifecycle (assumption 6) and one open defect per source (assumption 1) are the database's rules, whatever the
application does; the current state is derived from the latest events (the view defect_current); a defect outlives its feed.
By raw SQL on the test's session; each refusal is checked by its message or constraint name."""

from __future__ import annotations

import json
import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from core.repositories.feeds import FeedRepository

DEFECT = ("INSERT INTO defects (title, source_kind, source_ref, feed_id, feed_code, rule_key, severity, owner, created_by) "
          "VALUES (:title, :kind, :ref, :feed, :code, :rule, :sev, :owner, :by) RETURNING id")
EVENT = ("INSERT INTO defect_events (defect_id, event, from_value, to_value, actor, note, related_defect_id, detail) "
         "VALUES (:defect, :event, :frm, :to, :actor, :note, :related, CAST(:detail AS jsonb))")
OPEN = ("open", "assigned", "in_progress", "fixed", "verified")


def new_defect(session, *, raised: bool = True, **over) -> uuid.UUID:
    fields = dict(title="BEST_SALES flagged on every row", kind="exception_group", ref=f"feed|rule|{uuid.uuid4()}",
                  feed=uuid.uuid4(), code="syn_x", rule=None, sev="medium", owner="dev-data-owner", by="dev-backend-team")
    fields.update(over)
    defect = session.execute(text(DEFECT), fields).scalar_one()
    if raised:
        event(session, defect, "raised", to="open")
    return defect


def event(session, defect, kind, *, frm=None, to=None, actor="dev-backend-team", note=None, related=None, detail=None):
    session.execute(text(EVENT), dict(defect=defect, event=kind, frm=frm, to=to, actor=actor, note=note, related=related,
                                      detail=json.dumps(detail or {})))


def status_of(session, defect) -> str | None:
    return session.execute(text("SELECT status FROM defect_current WHERE id = :d"), {"d": defect}).scalar_one()


def move(session, defect, to, **kw):
    event(session, defect, "status", frm=status_of(session, defect), to=to, **kw)


def assign(session, defect, person="dev-data-steward"):
    cur = session.execute(text("SELECT assignee FROM defect_current WHERE id = :d"), {"d": defect}).scalar_one()
    event(session, defect, "assigned", frm=cur, to=person)


def walk(session, defect, upto: str):
    """Bring a raised defect to `upto` along the lifecycle."""
    path = ["assigned", "in_progress", "fixed", "verified", "closed"]
    for step in path[:path.index(upto) + 1]:
        if step == "assigned":
            assign(session, defect)
        move(session, defect, step)


def refused(session, match: str, work):
    with pytest.raises(DBAPIError, match=match):
        with session.begin_nested():
            work()


# ---------------------------------------------------------------- numbers, shape and append-only

def test_numbers_follow_the_sequence_and_are_padded_to_four_digits(db_session):
    first, second = new_defect(db_session), new_defect(db_session)
    rows = dict(db_session.execute(text("SELECT id, number FROM defects WHERE id IN (:a, :b)"), {"a": first, "b": second}).all())
    one, two = rows[first], rows[second]
    assert one.startswith("DEF-") and len(one) >= 8 and one[4:].isdigit()
    assert int(two[4:]) == int(one[4:]) + 1


@pytest.mark.parametrize(("seq", "number"), [(7, "DEF-0007"), (9999, "DEF-9999"), (12345, "DEF-12345")])
def test_the_number_is_padded_to_four_digits_and_longer_when_it_must_be(db_session, seq, number):
    got = db_session.execute(text(
        "INSERT INTO defects (seq, title, source_kind, source_ref, severity, owner, created_by) OVERRIDING SYSTEM VALUE "
        "VALUES (:s, 't', 'manual', :r, 'low', 'o', 'c') RETURNING number"), {"s": seq, "r": f"manual|{uuid.uuid4()}"})
    assert got.scalar_one() == number


@pytest.mark.parametrize(("over", "constraint"), [
    (dict(sev="urgent"), "severity"), (dict(kind="gossip"), "source_kind"), (dict(title="  "), "title"),
    (dict(ref=" "), "source_ref"), (dict(owner=""), "owner"), (dict(by=" "), "created_by")])
def test_a_malformed_defect_names_the_check_that_refused_it(db_session, over, constraint):
    refused(db_session, constraint, lambda: new_defect(db_session, raised=False, **over))


@pytest.mark.parametrize("kind", ["exception_group", "drift_finding", "held_load", "failed_load", "pipeline_run", "delivery",
                                  "provider_referral", "recurring_pattern", "rule_failure", "manual"])
def test_every_source_kind_is_accepted(db_session, kind):
    new_defect(db_session, kind=kind)


def test_a_defect_has_no_foreign_key_to_its_feed(db_session):
    new_defect(db_session, feed=uuid.uuid4())  # the feed id names no feeds row


def test_nothing_is_changed_deleted_or_truncated_on_any_of_the_three_tables(db_session):
    defect = new_defect(db_session)
    db_session.execute(text("INSERT INTO defect_dismissals (source_kind, source_ref, marker, dismissed_by) "
                            "VALUES ('rule_failure', 'f|r', 'm', 'dev-operator')"))
    for sql in ("UPDATE defects SET title = 'x' WHERE id = :d", "DELETE FROM defects WHERE id = :d",
                "UPDATE defect_events SET note = 'x' WHERE defect_id = :d", "DELETE FROM defect_events WHERE defect_id = :d",
                "UPDATE defect_dismissals SET note = 'x' WHERE marker = 'm'", "DELETE FROM defect_dismissals WHERE marker = 'm'"):
        refused(db_session, "append-only", lambda sql=sql: db_session.execute(text(sql), {"d": defect}))
    for table in ("defects", "defect_events", "defect_dismissals"):
        refused(db_session, "append-only|TRUNCATE", lambda table=table: db_session.execute(text(f"TRUNCATE {table} CASCADE")))


def test_a_dismissal_is_recorded_once_per_source_and_marker(db_session):
    sql = ("INSERT INTO defect_dismissals (source_kind, source_ref, marker, dismissed_by) "
           "VALUES ('rule_failure', 'f|r', :m, 'dev-operator')")
    db_session.execute(text(sql), {"m": "load-1"})
    db_session.execute(text(sql), {"m": "load-2"})  # a newer occurrence may be dismissed too
    refused(db_session, "uq_defect_dismissals", lambda: db_session.execute(text(sql), {"m": "load-1"}))


# ---------------------------------------------------------------- raising, and the state the events give

def test_a_new_defect_is_open_with_no_assignee_and_the_severity_it_was_raised_with(db_session):
    defect = new_defect(db_session, sev="high")
    row = db_session.execute(text("SELECT status, assignee, severity FROM defect_current WHERE id = :d"), {"d": defect}).one()
    assert tuple(row) == ("open", None, "high")


def test_a_defect_is_raised_once(db_session):
    defect = new_defect(db_session)
    refused(db_session, "already raised|uq_defect_events_one_raised", lambda: event(db_session, defect, "raised", to="open"))


def test_no_event_may_come_before_the_defect_is_raised(db_session):
    defect = new_defect(db_session, raised=False)
    refused(db_session, "has not been raised", lambda: event(db_session, defect, "comment", note="hello"))
    assert status_of(db_session, defect) is None


def test_a_defect_is_raised_open(db_session):
    defect = new_defect(db_session, raised=False)
    refused(db_session, "raised open", lambda: event(db_session, defect, "raised", to="fixed"))


def test_the_latest_assignment_and_severity_event_give_the_current_assignee_and_severity(db_session):
    defect = new_defect(db_session, sev="low")
    assign(db_session, defect, "dev-data-steward")
    assign(db_session, defect, "dev-data-owner")
    event(db_session, defect, "severity", frm="low", to="critical")
    row = db_session.execute(text("SELECT assignee, severity FROM defect_current WHERE id = :d"), {"d": defect}).one()
    assert tuple(row) == ("dev-data-owner", "critical")


# ---------------------------------------------------------------- the lifecycle

def test_a_defect_walks_open_assigned_in_progress_fixed_verified_closed(db_session):
    defect = new_defect(db_session)
    seen = [status_of(db_session, defect)]
    for step in ("assigned", "in_progress", "fixed", "verified", "closed"):
        if step == "assigned":
            assign(db_session, defect)
        move(db_session, defect, step)
        seen.append(status_of(db_session, defect))
    assert seen == ["open", "assigned", "in_progress", "fixed", "verified", "closed"]


@pytest.mark.parametrize("start", ["open", "assigned", "in_progress", "fixed", "verified"])
@pytest.mark.parametrize("end", ["rejected", "duplicate", "wont_fix"])
def test_any_open_state_may_end_as_rejected_duplicate_or_wont_fix(db_session, start, end):
    defect = new_defect(db_session)
    if start != "open":
        walk(db_session, defect, start)
    other = new_defect(db_session)
    move(db_session, defect, end, note="the owner says so", related=other if end == "duplicate" else None)
    assert status_of(db_session, defect) == end


@pytest.mark.parametrize(("start", "to"), [
    ("open", "in_progress"), ("open", "fixed"), ("open", "verified"), ("open", "closed"), ("assigned", "fixed"),
    ("assigned", "closed"), ("in_progress", "verified"), ("in_progress", "assigned"), ("fixed", "closed"),
    ("fixed", "in_progress"), ("verified", "fixed"), ("verified", "in_progress"), ("closed", "verified"),
    ("closed", "assigned"), ("open", "open")])
def test_a_move_that_skips_a_step_or_goes_back_is_refused(db_session, start, to):
    defect = new_defect(db_session)
    if start != "open":
        walk(db_session, defect, start)
    refused(db_session, "not allowed", lambda: move(db_session, defect, to))
    assert status_of(db_session, defect) == start


@pytest.mark.parametrize("end", ["rejected", "duplicate", "wont_fix"])
@pytest.mark.parametrize("to", ["open", "assigned", "in_progress", "fixed", "verified", "closed", "rejected"])
def test_nothing_moves_a_defect_out_of_rejected_duplicate_or_wont_fix_by_a_status_event(db_session, end, to):
    defect, other = new_defect(db_session), new_defect(db_session)
    move(db_session, defect, end, note="why", related=other if end == "duplicate" else None)
    refused(db_session, "not allowed", lambda: move(db_session, defect, to, note="x", related=other))


def test_a_status_event_names_the_status_the_defect_is_in(db_session):
    defect = new_defect(db_session)
    walk(db_session, defect, "assigned")
    refused(db_session, "is assigned, not open", lambda: event(db_session, defect, "status", frm="open", to="in_progress"))


def test_assigned_needs_an_assignee(db_session):
    defect = new_defect(db_session)
    refused(db_session, "needs an assignee", lambda: move(db_session, defect, "assigned"))
    assign(db_session, defect)
    move(db_session, defect, "assigned")


def test_wont_fix_needs_a_reason(db_session):
    defect = new_defect(db_session)
    refused(db_session, "reason", lambda: move(db_session, defect, "wont_fix"))
    refused(db_session, "reason", lambda: move(db_session, defect, "wont_fix", note="   "))
    move(db_session, defect, "wont_fix", note="the provider will not change the file")


def test_a_duplicate_names_another_defect(db_session):
    defect = new_defect(db_session)
    refused(db_session, "another defect", lambda: move(db_session, defect, "duplicate"))
    refused(db_session, "another defect", lambda: move(db_session, defect, "duplicate", related=defect))
    refused(db_session, "fk_defect_events_related_defect_id", lambda: move(db_session, defect, "duplicate", related=uuid.uuid4()))
    move(db_session, defect, "duplicate", related=new_defect(db_session))


@pytest.mark.parametrize("start", ["fixed", "verified", "closed"])
def test_a_fixed_verified_or_closed_defect_is_reopened(db_session, start):
    defect = new_defect(db_session)
    walk(db_session, defect, start)
    event(db_session, defect, "reopened", frm=start, to="open")
    assert status_of(db_session, defect) == "open"


@pytest.mark.parametrize("start", ["open", "assigned", "in_progress", "rejected", "duplicate", "wont_fix"])
def test_any_other_defect_is_not_reopened(db_session, start):
    defect, other = new_defect(db_session), new_defect(db_session)
    if start in ("rejected", "duplicate", "wont_fix"):
        move(db_session, defect, start, note="why", related=other if start == "duplicate" else None)
    elif start != "open":
        walk(db_session, defect, start)
    refused(db_session, "cannot be reopened", lambda: event(db_session, defect, "reopened", frm=status_of(db_session, defect), to="open"))


def test_a_comment_may_be_added_in_any_state_but_assigning_and_severity_need_an_open_defect(db_session):
    defect = new_defect(db_session)
    move(db_session, defect, "rejected", note="not a defect")
    event(db_session, defect, "comment", note="noted after the fact")
    refused(db_session, "is rejected", lambda: assign(db_session, defect))
    refused(db_session, "is rejected", lambda: event(db_session, defect, "severity", frm="medium", to="high"))


def test_a_severity_event_names_the_current_severity_and_a_known_one(db_session):
    defect = new_defect(db_session, sev="medium")
    refused(db_session, "severity is medium", lambda: event(db_session, defect, "severity", frm="low", to="high"))
    refused(db_session, "ck_defect_events_to_value|severity", lambda: event(db_session, defect, "severity", frm="medium", to="urgent"))
    event(db_session, defect, "severity", frm="medium", to="high")


def test_an_assignment_names_the_current_assignee(db_session):
    defect = new_defect(db_session)
    assign(db_session, defect, "dev-data-steward")
    refused(db_session, "assignee is", lambda: event(db_session, defect, "assigned", frm=None, to="dev-data-owner"))


@pytest.mark.parametrize(("kind", "to"), [("status", "defrosted"), ("reopened", "fixed")])
def test_an_event_whose_new_value_does_not_fit_its_kind_is_refused(db_session, kind, to):
    defect = new_defect(db_session)  # the guard names the move first; the check is the backstop for a row the guard lets by
    refused(db_session, "ck_defect_events_to_value|not allowed|cannot be reopened",
            lambda: event(db_session, defect, kind, frm="open", to=to))
    refused(db_session, "ck_defect_events_to_value|names a person", lambda: event(db_session, defect, "assigned", frm=None, to=None))


@pytest.mark.parametrize("kind", ["status", "reopened", "severity"])
def test_a_missing_new_value_is_refused_not_passed_as_unknown(db_session, kind):
    defect = new_defect(db_session)
    walk(db_session, defect, "fixed")  # a state from which every one of the three events is possible
    refused(db_session, "not allowed|ck_defect_events_to_value", lambda: event(
        db_session, defect, kind, frm="fixed" if kind != "severity" else "medium", to=None))
    assert status_of(db_session, defect) == "fixed"


@pytest.mark.parametrize("over", [dict(feed=uuid.uuid4(), code=None), dict(feed=uuid.uuid4(), code="  ")])
def test_a_defect_that_names_a_feed_names_its_code(db_session, over):
    refused(db_session, "feed_code_with_feed", lambda: new_defect(db_session, raised=False, **over))


def test_a_defect_that_names_a_product_names_its_code(db_session):
    sql = ("INSERT INTO defects (title, source_kind, source_ref, product_id, severity, owner, created_by) "
           "VALUES ('t', 'manual', :r, :p, 'low', 'o', 'c')")
    refused(db_session, "product_code_with_product", lambda: db_session.execute(text(sql), {"r": "manual|9", "p": uuid.uuid4()}))
    db_session.execute(text(sql.replace("product_id,", "product_id, product_code,").replace(":p,", ":p, 'syn_p',")),
                       {"r": "manual|9", "p": uuid.uuid4()})


def test_the_lists_the_steps_use_are_the_lists_migration_0042_wrote(db_session):
    from core.domain import defect as domain

    def allowed(table, column):  # the values of the first IN (...) of a check, as the database stores them
        sql = db_session.execute(text(
            "SELECT pg_get_constraintdef(oid) FROM pg_constraint WHERE conrelid = CAST(:t AS regclass) AND conname = :c"),
            {"t": table, "c": column}).scalar_one()
        return set(__import__("re").findall(r"'([a-z_]+)'", sql))

    assert allowed("defects", "ck_defects_source_kind") == set(domain.SOURCE_KINDS)
    assert allowed("defects", "ck_defects_severity") == set(domain.DEFECT_SEVERITIES)
    assert allowed("defect_events", "ck_defect_events_event") == set(domain.EVENTS)
    assert set(domain.MOVES) <= allowed("defect_events", "ck_defect_events_to_value")
    assert set(domain.STATUSES) == {"open", *domain.MOVES}


# ---------------------------------------------------------------- one open defect per source

def test_a_second_defect_on_a_source_that_has_an_open_one_is_refused(db_session):
    ref = f"feed|rule|{uuid.uuid4()}"
    new_defect(db_session, ref=ref)
    refused(db_session, "already open on this source", lambda: new_defect(db_session, ref=ref))


def test_the_same_ref_of_another_source_kind_is_another_source(db_session):
    ref = f"feed|{uuid.uuid4()}"
    new_defect(db_session, ref=ref, kind="provider_referral")
    new_defect(db_session, ref=ref, kind="exception_group")


@pytest.mark.parametrize("end", ["closed", "rejected", "duplicate", "wont_fix"])
def test_a_source_may_have_a_new_defect_once_the_old_one_is_terminal(db_session, end):
    ref = f"feed|rule|{uuid.uuid4()}"
    old, other = new_defect(db_session, ref=ref), new_defect(db_session)
    if end == "closed":
        walk(db_session, old, "closed")
    else:
        move(db_session, old, end, note="why", related=other if end == "duplicate" else None)
    new_defect(db_session, ref=ref)


@pytest.mark.parametrize("state", OPEN)
def test_every_open_state_blocks_a_second_defect_on_the_source(db_session, state):
    ref = f"feed|rule|{uuid.uuid4()}"
    first = new_defect(db_session, ref=ref)
    if state != "open":
        walk(db_session, first, state)
    refused(db_session, "already open on this source", lambda: new_defect(db_session, ref=ref))


def test_a_closed_defect_cannot_be_reopened_while_another_is_open_on_its_source(db_session):
    ref = f"feed|rule|{uuid.uuid4()}"
    old = new_defect(db_session, ref=ref)
    walk(db_session, old, "closed")
    new_defect(db_session, ref=ref)
    refused(db_session, "already open on this source", lambda: event(db_session, old, "reopened", frm="closed", to="open"))
    assert status_of(db_session, old) == "closed"


# ---------------------------------------------------------------- a defect outlives its feed

def test_deleting_the_feed_leaves_its_defects_and_their_events(db_session):
    feed = FeedRepository(db_session).create_candidate(code="syn_defect_outlives", name="Outlives").id
    defect = new_defect(db_session, feed=feed, code="syn_defect_outlives")
    event(db_session, defect, "comment", note="seen")
    db_session.execute(text("SELECT amaze_delete_feed(:f, 'dev-operator', 'the demo is over')"), {"f": feed})
    assert db_session.execute(text("SELECT count(*) FROM feeds WHERE id = :f"), {"f": feed}).scalar_one() == 0
    assert db_session.execute(text("SELECT count(*) FROM defects WHERE id = :d"), {"d": defect}).scalar_one() == 1
    assert db_session.execute(text("SELECT count(*) FROM defect_events WHERE defect_id = :d"), {"d": defect}).scalar_one() == 2
    assert status_of(db_session, defect) == "open"
