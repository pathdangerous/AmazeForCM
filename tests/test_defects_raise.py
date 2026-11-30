"""Phase 7.25 T2: raising a defect from each place a problem shows (plan docs/plans/phase-7.25.md, assumptions 2, 9, 10, 11 and 13).

The evidence is built by code from the tables and copied into the first event; a person's title and description are theirs. A
second raise on a source that already has an open defect is `already_open` (it names the number and writes a `linked` event, no
second defect, no notice). Every refusal is a typed outcome. No model is called here: proposal_log stays empty.
"""

from __future__ import annotations

import hashlib
import uuid
from datetime import UTC, datetime, time, timedelta

import pytest
from sqlalchemy import func, select, text

from core.domain.load import LoadStageDraft
from core.domain.schedule import ScheduleInput
from core.repositories.defects import DefectRepository
from core.repositories.go_lives import GoLiveRepository
from core.repositories.loads import LoadRepository
from core.repositories.notifications import NotificationRepository
from core.repositories.schedules import FeedScheduleRepository
from core.repositories.tables import ProposalLogEntry
from core.steps.defect_sources import evidence_of
from core.steps.defects import AlreadyOpen, Raised, SourceNotFound, raise_defect
from core.steps.deliveries import deliveries_for_feed
from core.steps.patterns import find_patterns
from ports.config import Settings
from ports.notify.inapp import InAppNotifier
from tests.configured import VOLUME_RULE, certified_load, go_live
from tests.conftest import dev_user_for
from tests.impact_world import world as product_world  # noqa: F401 (a fixture)
from tests.reporting import loaded_on
from tests.test_exception_fixes import a_held_load_with_three_kinds_of_group, agent, propose  # noqa: F401
from tests.test_exception_manager import approve
from tests.test_exceptions_view import deliver, world  # noqa: F401 (world is a fixture)

STEWARD, OWNER, BACKEND = dev_user_for("data_steward"), dev_user_for("data_owner"), dev_user_for("backend_team")
MANAGER = dev_user_for("exception_manager")  # phase 7.26: moving a defect is the exception manager's
SETTINGS = Settings(_env_file=None)


def raised(world, kind, ref, *, user=BACKEND, **kw):
    result = raise_defect(world.session, user=user, source_kind=kind, source_ref=ref, title=kw.pop("title", "A defect"),
                          description=kw.pop("description", "What is wrong."), notifier=InAppNotifier(world.session),
                          settings=SETTINGS, **kw)
    return result


def raised_ok(world, kind, ref, **kw) -> Raised:
    result = raised(world, kind, ref, **kw)
    assert isinstance(result, Raised), result
    return result


def raised_event(world, defect):
    return DefectRepository(world.session).events(defect.id)[0]


def log_rows(world) -> int:
    return world.session.scalar(select(func.count()).select_from(ProposalLogEntry)) or 0


# ---------------------------------------------------------------- one test per source: what is copied, and what the defect names


def test_an_exception_group_is_raised_with_its_rows_and_samples_as_evidence(world):
    held = a_held_load_with_three_kinds_of_group(world)
    ref = f"{world.feed}|{VOLUME_RULE}|9"
    calls_before = log_rows(world)
    done = raised_ok(world, "exception_group", ref, title="Volume is 200000 on a row")
    defect, event = done.defect, raised_event(world, done.defect)
    assert (defect.source_kind, defect.source_ref, defect.rule_key, defect.status) == ("exception_group", ref, VOLUME_RULE, "open")
    assert defect.feed_id == world.feed and defect.feed_code == "syn_exceptions" and defect.created_by == BACKEND.id
    ev = event.detail["evidence"]
    assert (ev["load_id"], ev["rule_key"], ev["pattern"], ev["rows_flagged"]) == (str(held.id), VOLUME_RULE, "9", 1)
    assert ev["samples"] and event.detail["description"] == "What is wrong."
    assert log_rows(world) == calls_before  # raising calls no model


def test_a_group_referred_to_the_provider_is_raised_with_the_referral(world, agent):
    held = a_held_load_with_three_kinds_of_group(world)
    propose(world, agent, held.id)
    approve(world, held.id, [VOLUME_RULE], MANAGER)  # the volume group is a referral
    done = raised_ok(world, "provider_referral", f"{world.feed}|{VOLUME_RULE}|9")
    ev = raised_event(world, done.defect).detail["evidence"]
    assert (ev["rule_key"], ev["pattern"], ev["decided_by"]) == (VOLUME_RULE, "9", MANAGER.id) and ev["reason"]
    assert done.defect.rule_key == VOLUME_RULE


def test_a_held_load_is_raised_with_its_status_trust_score_and_code_version(world):
    held = a_held_load_with_three_kinds_of_group(world)
    done = raised_ok(world, "held_load", str(held.id))
    ev = raised_event(world, done.defect).detail["evidence"]
    assert (ev["status"], ev["trust_score"], ev["flagged_rows"], ev["rows"]) == ("held", 50.0, 3, 6)
    live = GoLiveRepository(world.session).latest(world.feed)
    assert ev["load_id"] == str(held.id) and ev["code_version"] == live.version and done.defect.feed_code == "syn_exceptions"


def failed_scheduled_load(session, feed_id, go_live_id):
    """A scheduled load that step 12 passed and the engine rolled back (the database wants the arrival first)."""
    repo = LoadRepository(session)
    load = repo.create(feed_id=feed_id, file_ref=f"local://raw/{feed_id}/f.csv", purpose="scheduled", go_live_id=go_live_id)
    repo.record_arrival(load.id, outcome="on_time_complete", detail={}, content_sha256=hashlib.sha256(load.id.bytes).hexdigest())
    now = datetime.now(UTC)
    repo.record_stages(load.id, [LoadStageDraft(stage="raw", outcome="failed_rolled_back", rows_in=1, rows_out=0, detail={},
                                                started_at=now, finished_at=now)])
    return repo.finish(load.id, status="failed_rolled_back", failed_stage="raw", failure="Synthetic.")


def test_a_failed_load_is_raised_with_the_stage_and_the_failure(world):
    load = failed_scheduled_load(world.session, world.feed, world.live.id)
    done = raised_ok(world, "failed_load", str(load.id))
    ev = raised_event(world, done.defect).detail["evidence"]
    assert (ev["status"], ev["failed_stage"], ev["failure"]) == ("failed_rolled_back", "raw", "Synthetic.")


def test_a_failed_pipeline_run_is_raised_with_its_stages(db_session, glossary, tmp_path):
    from core.steps.pipeline import record_pipeline_run
    from ports.pipeline.local import LocalGitPipeline
    from tests.test_pipeline import attempt_with
    from tests.test_onboarding import make_world, run_to

    w = make_world(db_session, tmp_path)
    run_to(w, "go_live")
    _, attempt = attempt_with(w, tmp_path, LocalGitPipeline(tmp_path / "r", git="no-such-git-executable"))
    run = record_pipeline_run(w.session, attempt)
    assert run.outcome == "failed_at_commit"
    done = raised_ok(w, "pipeline_run", str(run.id))
    ev = raised_event(w, done.defect).detail["evidence"]
    assert ev["outcome"] == "failed_at_commit" and [s["status"] for s in ev["stages"]][:2] == ["failed", "skipped"]
    assert done.defect.severity == "medium"  # a pipeline run has no impact to judge (assumption 10)


def test_a_passing_pipeline_run_is_not_a_source(db_session, glossary, tmp_path):
    from core.steps.pipeline import record_pipeline_run
    from tests.test_pipeline import attempt_with
    from tests.test_onboarding import make_world, run_to

    w = make_world(db_session, tmp_path)
    run_to(w, "go_live")
    _, attempt = attempt_with(w, tmp_path)
    run = record_pipeline_run(w.session, attempt)
    assert run.outcome == "passed"
    result = raised(w, "pipeline_run", str(run.id))
    assert isinstance(result, SourceNotFound) and "passed" in result.reason


def test_a_missing_delivery_is_raised_with_its_due_time_and_schedule(world):
    FeedScheduleRepository(world.session).add_version(
        feed_id=world.feed, schedule=ScheduleInput(kind="recurring", frequency="daily", expected_time=time(0, 0), grace_minutes=60),
        decided_by="dev-data-owner")
    certified_load(world.session, world.feed, "released")
    now = datetime.now(UTC) + timedelta(days=3)
    shown = deliveries_for_feed(world.session, world.feed, window="all", now=now)
    missing = [r for r in shown.rows if r.status == "missing"]
    assert missing
    due = missing[0].due_at
    done = raised_ok(world, "delivery", f"{world.feed}|{due.isoformat()}", now=now)
    ev = raised_event(world, done.defect).detail["evidence"]
    assert ev["status"] == "missing" and ev["schedule_version"] == missing[0].schedule_version
    assert datetime.fromisoformat(ev["due_at"]) == due
    assert done.defect.feed_id == world.feed


def test_a_delivery_that_came_on_time_is_not_a_source(world):
    FeedScheduleRepository(world.session).add_version(
        feed_id=world.feed, schedule=ScheduleInput(kind="recurring", frequency="daily", expected_time=time(0, 0), grace_minutes=1440),
        decided_by="dev-data-owner")
    result = raised(world, "delivery", f"{world.feed}|2020-01-01T00:00:00+00:00")
    assert isinstance(result, SourceNotFound)


def test_a_drift_finding_is_raised_with_the_column_and_the_load(product_world):
    w = product_world
    load = certified_load(w.session, w.feed.id, "released",
                          arrival_detail={"drift": {"missing_columns": ["traded_qty"]}})
    done = raised_ok(w, "drift_finding", f"{w.feed.id}|missing_column|traded_qty")
    ev = raised_event(w, done.defect).detail["evidence"]
    assert (ev["finding"], ev["column"], ev["load_id"]) == ("missing_column", "traded_qty", str(load.id))
    assert done.defect.severity == "high"  # a column a consumer has disappears: breaking -> high (assumption 10)
    assert done.defect.product_code == "syn_loadable" and done.defect.element_key == "volume"


def test_a_finding_the_latest_drift_does_not_hold_is_not_a_source(product_world):
    w = product_world
    certified_load(w.session, w.feed.id, "released", arrival_detail={"drift": {"missing_columns": ["traded_qty"]}})
    assert isinstance(raised(w, "drift_finding", f"{w.feed.id}|missing_column|other"), SourceNotFound)


def test_a_recurring_pattern_is_raised_with_its_dates(world):
    for day in ("2026-11-02", "2026-11-09", "2026-11-16"):  # Mondays
        loaded_on(world.session, world.feed, world.live.id, datetime.fromisoformat(day).replace(hour=8, tzinfo=UTC),
                  flags={"price_not_negative": 2})
    loaded_on(world.session, world.feed, world.live.id, datetime(2026, 11, 23, 8, tzinfo=UTC), flags={})  # a Monday that did not
    now = datetime(2026, 11, 30, 12, tzinfo=UTC)
    [pattern] = [p for p in find_patterns(world.session, feed_ids=[world.feed], as_of=now) if p.dimension == "weekday"]
    done = raised_ok(world, "recurring_pattern", f"{world.feed}|price_not_negative|weekday|Monday", now=now)
    ev = raised_event(world, done.defect).detail["evidence"]
    assert (ev["failing_loads"], ev["loads_in_window"], ev["value"]) == (pattern.failing_loads, pattern.loads_in_window, "Monday")
    assert [e["received_on"] for e in ev["dates"]] == ["2026-11-02", "2026-11-09", "2026-11-16"]


def test_a_rule_that_failed_the_last_loads_in_a_row_is_raised_with_those_loads(world):
    ids = [loaded_on(world.session, world.feed, world.live.id, datetime(2026, 11, d, 8, tzinfo=UTC), flags={"r": 3}).id
           for d in (3, 4, 5)]
    now = datetime(2026, 11, 6, tzinfo=UTC)
    done = raised_ok(world, "rule_failure", f"{world.feed}|r", now=now)
    ev = raised_event(world, done.defect).detail["evidence"]
    assert ev["consecutive_loads"] == 3 and [x["load_id"] for x in ev["loads"]] == [str(i) for i in reversed(ids)]
    assert done.defect.rule_key == "r"


def test_a_rule_that_did_not_fail_the_newest_load_is_not_a_source(world):
    loaded_on(world.session, world.feed, world.live.id, datetime(2026, 11, 3, 8, tzinfo=UTC), flags={"r": 3})
    loaded_on(world.session, world.feed, world.live.id, datetime(2026, 11, 4, 8, tzinfo=UTC), flags={})
    assert isinstance(raised(world, "rule_failure", f"{world.feed}|r", now=datetime(2026, 11, 6, tzinfo=UTC)), SourceNotFound)


def test_a_manual_defect_names_its_feed_rule_and_element_and_gets_its_own_source(world):
    first = raised_ok(world, "manual", None, feed="syn_exceptions", rule_key="r", element_key="volume")
    second = raised_ok(world, "manual", None, feed=str(world.feed))
    assert first.defect.source_ref.startswith("manual|") and first.defect.source_ref != second.defect.source_ref
    assert (first.defect.feed_id, first.defect.feed_code, first.defect.rule_key, first.defect.element_key) == (
        world.feed, "syn_exceptions", "r", "volume")
    assert raised_event(world, first.defect).detail["evidence"] == {"entered_by": BACKEND.id}


def test_a_manual_defect_needs_no_feed_and_a_feed_that_does_not_exist_is_a_typed_refusal(world):
    assert raised_ok(world, "manual", None).defect.feed_id is None
    assert isinstance(raised(world, "manual", None, feed="syn_nowhere"), SourceNotFound)


GHOST = "00000000-0000-4000-8000-0000000000aa"  # fixed: a parametrized id must be the same in every xdist worker


@pytest.mark.parametrize("kind, ref", [
    ("exception_group", "not-a-ref"), ("exception_group", f"{GHOST}|r|9"), ("held_load", GHOST),
    ("held_load", "not-a-uuid"), ("failed_load", GHOST), ("pipeline_run", GHOST),
    ("delivery", "x|y"), ("drift_finding", f"{GHOST}|new_column|c"), ("provider_referral", f"{GHOST}|r|9"),
    ("recurring_pattern", f"{GHOST}|r|weekday|Monday"), ("rule_failure", f"{GHOST}|r")])
def test_a_source_the_tables_do_not_hold_is_source_not_found_and_writes_nothing(world, kind, ref):
    result = raised(world, kind, ref)
    assert isinstance(result, SourceNotFound) and result.reason
    assert world.session.scalar(select(func.count()).select_from(text("defects"))) == 0


def test_a_load_that_is_not_held_is_not_a_held_load_source(world):
    released = certified_load(world.session, world.feed, "released")
    assert isinstance(raised(world, "held_load", str(released.id)), SourceNotFound)
    assert isinstance(raised(world, "failed_load", str(released.id)), SourceNotFound)


# ---------------------------------------------------------------- one open defect per source


def test_raising_a_source_that_has_an_open_defect_names_it_and_links_instead(world):
    held = a_held_load_with_three_kinds_of_group(world)
    first = raised_ok(world, "held_load", str(held.id))
    again = raised(world, "held_load", str(held.id), user=OWNER, title="Another title")
    assert isinstance(again, AlreadyOpen) and again.number == first.defect.number and again.defect_id == first.defect.id
    repo = DefectRepository(world.session)
    assert len(repo.list_all()) == 1
    assert [e.event for e in repo.events(first.defect.id)] == ["raised", "linked"]
    linked = repo.events(first.defect.id)[1]
    assert linked.actor == OWNER.id and linked.detail["evidence"]["load_id"] == str(held.id)


def test_no_notice_is_written_for_already_open(world):
    held = a_held_load_with_three_kinds_of_group(world)
    raised_ok(world, "held_load", str(held.id), user=STEWARD)
    before = len(NotificationRepository(world.session).list_for(OWNER.id)) + len(NotificationRepository(world.session).list_for(STEWARD.id))
    raised(world, "held_load", str(held.id), user=STEWARD)
    after = len(NotificationRepository(world.session).list_for(OWNER.id)) + len(NotificationRepository(world.session).list_for(STEWARD.id))
    assert after == before


def test_a_source_may_be_raised_again_once_its_defect_is_closed(world):
    from core.steps.defects import move_defect

    held = a_held_load_with_three_kinds_of_group(world)
    first = raised_ok(world, "held_load", str(held.id))
    move_defect(world.session, user=MANAGER, defect_id=first.defect.id, to="rejected", note="not ours", notifier=InAppNotifier(world.session))
    second = raised_ok(world, "held_load", str(held.id))
    assert second.defect.id != first.defect.id and second.defect.number != first.defect.number


# ---------------------------------------------------------------- severity and owner defaults


def test_a_held_load_of_a_feed_with_a_product_is_medium_and_one_without_is_low(product_world, world):
    w = product_world
    held = certified_load(w.session, w.feed.id, "held")
    assert raised_ok(w, "held_load", str(held.id)).defect.severity == "medium"  # impact: changed
    other = a_held_load_with_three_kinds_of_group(world)
    assert raised_ok(world, "held_load", str(other.id)).defect.severity == "low"  # no product: no impact


def test_a_person_may_choose_the_severity_and_a_critical_one_is_only_ever_chosen(world):
    held = a_held_load_with_three_kinds_of_group(world)
    done = raised_ok(world, "held_load", str(held.id), severity="critical")
    assert done.defect.severity == "critical"
    assert raised_event(world, done.defect).to_value == "open"


def test_the_owner_is_the_feeds_owner_at_registration_else_the_person_who_raised_it(world):
    held = a_held_load_with_three_kinds_of_group(world)
    done = raised_ok(world, "held_load", str(held.id), user=STEWARD)
    registered_owner = world.session.execute(text(
        "SELECT owner_id FROM feed_registrations WHERE feed_id = :f ORDER BY version DESC LIMIT 1"), {"f": world.feed}).scalar_one()
    assert done.defect.owner == registered_owner
    manual = raised_ok(world, "manual", None, user=STEWARD)  # no feed: the person who raised it
    assert manual.defect.owner == STEWARD.id


def test_a_blank_title_is_a_refused_input_not_a_defect(world):
    from core.steps.errors import StepInputError

    with pytest.raises(StepInputError):
        raised(world, "manual", None, title="   ")
    with pytest.raises(StepInputError):
        raised(world, "manual", None, title="x" * 201)
    with pytest.raises(StepInputError):
        raised(world, "manual", None, description="y" * 4001)
    assert DefectRepository(world.session).list_all() == []


# ---------------------------------------------------------------- notices


def test_the_owner_is_told_once_of_a_new_defect_and_the_person_who_raised_it_is_not(world):
    held = a_held_load_with_three_kinds_of_group(world)
    done = raised_ok(world, "held_load", str(held.id), user=STEWARD)
    mine = NotificationRepository(world.session).list_for(done.defect.owner)
    assert [n.subject for n in mine if done.defect.number in n.subject] == [f"{done.defect.number} raised: A defect"]
    assert done.told == [done.defect.owner]
    assert not [n for n in NotificationRepository(world.session).list_for(STEWARD.id) if done.defect.number in n.subject]


def test_a_person_who_raises_their_own_feeds_defect_is_not_told_of_it(world):
    held = a_held_load_with_three_kinds_of_group(world)
    owner = world.session.execute(text("SELECT owner_id FROM feed_registrations WHERE feed_id = :f LIMIT 1"),
                                  {"f": world.feed}).scalar_one()
    done = raised_ok(world, "held_load", str(held.id), user=dev_user_for("data_owner"))
    assert done.defect.owner == owner == OWNER.id and done.told == []
