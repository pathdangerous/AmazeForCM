"""DefectRepository (phase 7.25, T1): it writes a defect with its `raised` event in one flush, adds events, reads the state the
latest events give, and records dismissals. It never commits and never decides anything (the steps do)."""

from __future__ import annotations

import uuid

import pytest

from core.repositories.defects import DefectRepository
from core.repositories.errors import DefectNotFound


def make(repo: DefectRepository, **over):
    fields = dict(title="BEST_SALES flagged on every row", source_kind="exception_group", source_ref=f"f|r|{uuid.uuid4()}",
                  feed_id=uuid.uuid4(), feed_code="syn_x", product_id=None, product_code=None, rule_key="BEST_SALES_RANGE",
                  element_key="BEST_SALES", severity="medium", owner="dev-data-owner", created_by="dev-backend-team",
                  description="Every row of the 7 May file is flagged.", evidence={"rows_flagged": 12})
    fields.update(over)
    return repo.create(**fields)


def test_create_writes_the_defect_and_its_raised_event_with_the_evidence(db_session):
    repo = DefectRepository(db_session)
    defect = make(repo)
    assert defect.number.startswith("DEF-") and (defect.status, defect.assignee, defect.severity) == ("open", None, "medium")
    (raised,) = repo.events(defect.id)
    assert (raised.event, raised.to_value, raised.actor) == ("raised", "open", "dev-backend-team")
    assert raised.detail == {"description": "Every row of the 7 May file is flagged.", "evidence": {"rows_flagged": 12}}


def test_add_event_moves_the_defect_and_the_state_follows_the_latest_events(db_session):
    repo = DefectRepository(db_session)
    defect = make(repo)
    repo.add_event(defect.id, "assigned", from_value=None, to_value="dev-data-steward", actor="dev-data-owner")
    repo.add_event(defect.id, "status", from_value="open", to_value="assigned", actor="dev-data-owner")
    repo.add_event(defect.id, "severity", from_value="medium", to_value="high", actor="dev-data-owner", note="the trade desk waits")
    now = repo.get(defect.id)
    assert (now.status, now.assignee, now.severity) == ("assigned", "dev-data-steward", "high")
    assert [e.event for e in repo.events(defect.id)] == ["raised", "assigned", "status", "severity"]
    assert now.updated_at >= now.created_at and now.closed_at is None


def test_closed_at_is_the_time_of_the_closing_event(db_session):
    repo = DefectRepository(db_session)
    defect = make(repo)
    repo.add_event(defect.id, "status", from_value="open", to_value="rejected", actor="dev-data-owner", note="not a defect")
    assert repo.get(defect.id).closed_at is None  # rejected is terminal but is not a close
    other = make(repo)
    repo.add_event(other.id, "assigned", from_value=None, to_value="dev-data-steward", actor="x")
    for frm, to in (("open", "assigned"), ("assigned", "in_progress"), ("in_progress", "fixed"), ("fixed", "verified"),
                    ("verified", "closed")):
        repo.add_event(other.id, "status", from_value=frm, to_value=to, actor="x")
    closed = repo.get(other.id)
    assert closed.status == "closed" and closed.closed_at is not None


def test_get_by_number_and_a_defect_that_does_not_exist(db_session):
    repo = DefectRepository(db_session)
    defect = make(repo)
    assert repo.get_by_number(defect.number).id == defect.id
    with pytest.raises(DefectNotFound):
        repo.get(uuid.uuid4())
    with pytest.raises(DefectNotFound):
        repo.get_by_number("DEF-0000")


def test_open_for_source_finds_the_open_defect_and_not_a_terminal_one(db_session):
    repo = DefectRepository(db_session)
    ref = f"f|r|{uuid.uuid4()}"
    assert repo.open_for_source("exception_group", ref) is None
    defect = make(repo, source_ref=ref)
    assert repo.open_for_source("exception_group", ref).id == defect.id
    assert repo.open_for_source("provider_referral", ref) is None  # another kind is another source
    repo.add_event(defect.id, "status", from_value="open", to_value="rejected", actor="x")
    assert repo.open_for_source("exception_group", ref) is None
    assert [d.id for d in repo.for_source("exception_group", ref)] == [defect.id]


def test_listing_gives_every_defect_newest_first_and_the_events_of_many_at_once(db_session):
    repo = DefectRepository(db_session)
    first, second = make(repo), make(repo)
    repo.add_event(first.id, "comment", from_value=None, to_value=None, actor="x", note="seen")
    listed = repo.list_all()
    assert [d.id for d in listed if d.id in (first.id, second.id)] == [second.id, first.id]
    events = repo.events_of([first.id, second.id])
    assert [e.event for e in events[first.id]] == ["raised", "comment"] and [e.event for e in events[second.id]] == ["raised"]


def test_a_dismissal_is_recorded_and_found_by_source_and_marker(db_session):
    repo = DefectRepository(db_session)
    assert repo.dismissed("rule_failure", "f|r") == set()
    repo.dismiss(source_kind="rule_failure", source_ref="f|r", marker="load-1", dismissed_by="dev-operator", note="known")
    repo.dismiss(source_kind="rule_failure", source_ref="f|r", marker="load-2", dismissed_by="dev-operator", note=None)
    assert repo.dismissed("rule_failure", "f|r") == {"load-1", "load-2"}
    assert repo.dismissed("rule_failure", "f|other") == set()
    assert repo.dismissed_markers() == {("rule_failure", "f|r", "load-1"), ("rule_failure", "f|r", "load-2")}
