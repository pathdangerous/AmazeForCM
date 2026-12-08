"""Phase 7.31, T1 (plan docs/plans/phase-7.31.md, 2.1 to 2.6): a feed's SLA is a person's setting. Versioned, who and when
kept, no model call; a ladder that does not fit is refused before anything is written."""

from __future__ import annotations

import pytest
from pydantic import ValidationError
from sqlalchemy import func, select

from core.domain.schedule import ScheduleInput
from core.domain.sla import SlaInput
from core.repositories.feeds import FeedRepository
from core.repositories.schedules import FeedScheduleRepository
from core.repositories.tables import ProposalLogEntry
from core.repositories.teams import TeamRepository
from core.steps.sla import InvalidSla, SlaNotSet, SlaSaved, SlaShown, set_sla, sla_of
from tests.conftest import dev_user_for

KNOWN = ("dev-exceptions", "dev-operator", "dev-backend-team")
FAILED = {"failed": [{"level": 1, "minutes": 0, "recipients": ["dev-exceptions"]},
                     {"level": 2, "minutes": 1, "recipients": ["dev-operator"]}]}


@pytest.fixture
def feed(db_session):
    return FeedRepository(db_session).create_candidate(code="syn_sla_step", name="SLA step").id


def save(session, feed, body, who="exception_manager"):
    return set_sla(session, feed_id=feed, sla=SlaInput.model_validate(body), user=dev_user_for(who), known_users=KNOWN)


def test_no_sla_is_sla_not_set(db_session, feed):
    assert isinstance(sla_of(db_session, feed), SlaNotSet)


def test_the_first_sla_is_version_1_and_an_edit_is_version_2(db_session, feed):
    before = db_session.scalar(select(func.count()).select_from(ProposalLogEntry))
    first = save(db_session, feed, FAILED)
    assert isinstance(first, SlaSaved) and first.sla.version == 1 and first.sla.decided_by == "dev-exceptions"
    second = save(db_session, feed, {**FAILED, "running_long": [{"level": 1, "minutes": 0, "recipients": ["dev-operator"]}],
                                     "running_long_minutes": 45}, who="backend_team")
    assert second.sla.version == 2 and second.sla.decided_by == "dev-backend-team"
    shown = sla_of(db_session, feed)
    assert isinstance(shown, SlaShown) and [v.version for v in shown.versions] == [1, 2]
    # phase 7.39: stored as events on one-member teams (failed -> load_failed and the three other outcome events)
    teams = TeamRepository(db_session)
    assert shown.current.event("running_long").sla_minutes == 45 and [
        teams.current(r.team_id).users for r in shown.current.event("load_failed").ladder] == [["dev-exceptions"], ["dev-operator"]]
    assert db_session.scalar(select(func.count()).select_from(ProposalLogEntry)) == before  # no model call


@pytest.mark.parametrize(("levels", "words"), [
    ([{"level": 1, "minutes": 0, "recipients": ["dev-exceptions"]}, {"level": 3, "minutes": 5, "recipients": ["dev-operator"]}],
     "numbered 1"),
    ([{"level": 1, "minutes": 0, "recipients": ["dev-exceptions"]}, {"level": 2, "minutes": 0, "recipients": ["dev-operator"]}],
     "more minutes"),
    ([{"level": 1, "minutes": 5, "recipients": ["dev-exceptions"]}], "0 minutes"),
    ([{"level": 1, "minutes": 0, "recipients": []}], "recipient"),
    ([{"level": n, "minutes": n * 5 - 5, "recipients": ["dev-operator"]} for n in range(1, 6)], "4 levels"),
])
def test_a_ladder_that_does_not_fit_is_refused_by_the_input(levels, words):
    with pytest.raises(ValidationError, match=words):
        SlaInput.model_validate({"failed": levels})


def test_running_long_needs_its_minutes():
    with pytest.raises(ValidationError, match="running long"):
        SlaInput.model_validate({"running_long": [{"level": 1, "minutes": 0, "recipients": ["dev-operator"]}]})


def test_an_unknown_user_is_refused_and_nothing_is_written(db_session, feed):
    with pytest.raises(InvalidSla, match="dev-nobody"):
        save(db_session, feed, {"failed": [{"level": 1, "minutes": 0, "recipients": ["dev-nobody"]}]})
    assert isinstance(sla_of(db_session, feed), SlaNotSet)


def test_a_one_time_feed_may_set_failed_and_running_long_but_not_late(db_session, feed):
    FeedScheduleRepository(db_session).add_version(feed_id=feed, schedule=ScheduleInput(kind="one_time"),
                                                   decided_by="dev-backend-team")
    late = {"late": [{"level": 1, "minutes": 0, "recipients": ["dev-exceptions"]}]}
    with pytest.raises(InvalidSla, match="one-time"):
        save(db_session, feed, late)
    ok = save(db_session, feed, {**FAILED, "running_long": [{"level": 1, "minutes": 0, "recipients": ["dev-operator"]}],
                                 "running_long_minutes": 30})
    assert ok.sla.version == 1 and len(ok.sla.event("running_long").ladder) == 1


def test_a_version_with_no_levels_switches_every_event_off(db_session, feed):
    save(db_session, feed, FAILED)
    off = save(db_session, feed, {})
    assert off.sla.version == 2 and off.sla.events_on() == []
