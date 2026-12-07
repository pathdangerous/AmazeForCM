"""Phase 7.31b, T3 (plan docs/plans/phase-7.31b.md, assumptions 10 to 15): "Schedule & SLA" is an onboarding step after Rules
and before Go-live. It has no agent and no job; it is done when a schedule exists; go-live is refused until it is done
(`schedule_not_set`). An onboarding made before the step existed never needs it. Stakeholders are a versioned setting."""

from __future__ import annotations

from datetime import date

import pytest
from sqlalchemy import func, select, text

from core.domain.contacts import ContactInput
from core.domain.onboarding import ONBOARDING_STEPS
from core.repositories.contacts import ContactRepository
from core.repositories.errors import ScheduleNotSet
from core.repositories.onboarding import OnboardingJobRepository
from core.repositories.proposals import ProposalRepository
from core.repositories.schedules import FeedScheduleRepository
from core.repositories.tables import ProposalLogEntry
from core.steps.onboarding import back, workspace
from core.steps.s11_go_live import decide_go_live
from core.steps.stakeholders import InvalidStakeholders, set_stakeholders, stakeholders_of
from ports.config import Settings
from ports.notify.inapp import InAppNotifier
from tests.conftest import running_app
from tests.schedules import DEFAULT_INPUT
from tests.test_onboarding import OPERATOR, IDENTITY, approve, current, events, make_world, run_to, work


def test_the_step_comes_after_rules_and_before_go_live():
    assert ONBOARDING_STEPS == ("upload", "profile", "mapping", "glossary", "transformations", "rules", "schedule",
                                "go_live", "first_load", "product_ready")


def test_the_step_has_no_agent_and_needs_a_schedule_to_be_done(db_session, glossary, tmp_path):
    w = make_world(db_session, tmp_path, schedule=None)  # a feed created with no schedule (as before 7.21)
    assert [s.name for s in workspace(db_session, session_id=w.session_id).steps] == list(ONBOARDING_STEPS)
    run_to(w, "schedule")
    ws = workspace(db_session, session_id=w.session_id, settings=w.settings)
    assert ws.steps[ONBOARDING_STEPS.index("schedule")].state == "ready" and ws.items == []
    assert OnboardingJobRepository(db_session).active_for_session(w.session_id) is None  # no agent, no job
    assert not ws.can_approve and "schedule" in (ws.blocked_by or "").lower()
    assert ws.inputs.not_set == ["Schedule", "SLA", "Load dependencies", "File-name pattern", "Stakeholders"]
    calls = db_session.scalar(select(func.count()).select_from(ProposalLogEntry))
    with pytest.raises(ScheduleNotSet) as refused:
        approve(w)
    assert refused.value.outcome == "schedule_not_set"
    db_session.rollback()
    FeedScheduleRepository(db_session).add_version(feed_id=w.feed_id, schedule=DEFAULT_INPUT, decided_by="dev-operator")
    db_session.commit()
    assert workspace(db_session, session_id=w.session_id, settings=w.settings).inputs.not_set == [
        "SLA", "Load dependencies", "File-name pattern", "Stakeholders"]
    advance = approve(w)
    assert advance.moved and advance.current_step == "go_live"
    assert db_session.scalar(select(func.count()).select_from(ProposalLogEntry)) == calls  # the step called no model
    assert [e.event for e in events(w, step="schedule")] == ["entered", "done"]


def test_go_live_is_refused_until_the_step_is_done(db_session, glossary, tmp_path):
    w = make_world(db_session, tmp_path)
    run_to(w, "go_live")
    (summary,) = ProposalRepository(db_session).list_for_feed(w.feed_id, "review_summary", "pending")
    back(db_session, session_id=w.session_id, to_step="rules", user=OPERATOR)  # Schedule & SLA is stale again
    db_session.commit()
    assert current(w).step_states["schedule"] == "stale"
    with pytest.raises(ScheduleNotSet):
        decide_go_live(db_session, proposal_id=summary.id, user=OPERATOR, decision="approved", note=None,
                       back_to_step=None, today=date.today(), hypercare_days=10, daily_run_utc="06:00",
                       notifier=InAppNotifier(db_session), backend_team=[], operations=[], role_holders=lambda r: [])


def test_an_onboarding_made_before_the_step_goes_from_rules_to_go_live_and_loads(db_session, glossary, tmp_path):
    w = make_world(db_session, tmp_path)
    # as a session made before 0053 stands: nine steps, no "schedule" (amaze_valid_step_states accepts both)
    db_session.execute(text("UPDATE onboarding_sessions SET step_states = step_states - 'schedule' WHERE id = :s"),
                       {"s": w.session_id})
    db_session.commit()
    assert [s.name for s in workspace(db_session, session_id=w.session_id).steps] == [
        s for s in ONBOARDING_STEPS if s != "schedule"]
    run_to(w, "rules")
    assert approve(w).current_step == "go_live"  # Rules goes straight to Go-live
    run_to(w, "go_live")
    approve(w)
    work(w)
    assert current(w).status == "done" and "schedule" not in current(w).step_states
    assert events(w, step="schedule") == []


def test_stakeholders_are_versioned_and_name_known_users_and_contacts(db_session):
    from core.repositories.feeds import FeedRepository

    feed = FeedRepository(db_session).create_candidate(code="syn_stakeholders", name="Stakeholders").id
    assert stakeholders_of(db_session, feed).outcome == "stakeholders_not_set"
    pat = ContactRepository(db_session).add_version(contact=ContactInput(
        name="Pat", email="pat@vendor.example", organisation="Vendor", side="sender"), decided_by="dev-backend-team")
    first = set_stakeholders(db_session, feed_id=feed, users=["dev-requester"], contacts=[pat.contact_id], user=OPERATOR,
                             identity=IDENTITY)
    second = set_stakeholders(db_session, feed_id=feed, users=[], contacts=[], user=OPERATOR, identity=IDENTITY)
    assert (first.stakeholders.version, second.stakeholders.version) == (1, 2)
    shown = stakeholders_of(db_session, feed)
    assert shown.outcome == "stakeholders_shown" and shown.current.users == [] and len(shown.versions) == 2
    with pytest.raises(InvalidStakeholders) as refused:
        set_stakeholders(db_session, feed_id=feed, users=["dev-nobody"], contacts=[], user=OPERATOR, identity=IDENTITY)
    assert refused.value.outcome == "unknown_user"


@pytest.fixture
async def client(db_session, migrated_engine):
    async with running_app(engine=migrated_engine, settings=Settings(_env_file=None), session=db_session) as c:
        yield c


@pytest.mark.anyio
async def test_the_backend_team_sets_stakeholders_and_every_backend_role_reads(client, db_session):
    from core.repositories.feeds import FeedRepository

    feed = FeedRepository(db_session).create_candidate(code="syn_api_stake", name="API stakeholders").id
    db_session.commit()  # the GET's read ends its transaction with a rollback
    url = f"/api/amaze/feeds/{feed}/stakeholders"
    assert (await client.get(url, headers={"X-Dev-User": "dev-data-steward"})).json()["outcome"] == "stakeholders_not_set"
    body = {"users": ["dev-requester"], "contacts": []}
    assert (await client.post(url, json=body, headers={"X-Dev-User": "dev-exceptions"})).status_code == 403
    saved = await client.post(url, json=body, headers={"X-Dev-User": "dev-operator"})
    assert saved.status_code == 200 and saved.json()["outcome"] == "stakeholders_saved", saved.text
    bad = await client.post(url, json={"users": ["dev-nobody"], "contacts": []}, headers={"X-Dev-User": "dev-operator"})
    assert bad.status_code == 422 and "unknown_user" in bad.text
