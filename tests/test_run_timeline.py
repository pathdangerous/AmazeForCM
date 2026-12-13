"""Phase 7.40, T1 (plan docs/plans/phase-7.40.md, assumptions 1 to 9): a load's run timeline, oldest first, built from what is
recorded; `run_events` holds the two times nothing recorded before (the arrival check, each dependent feed told). Read only;
no model call. Clocks are injected where the step takes one."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from sqlalchemy import func, select, text
from sqlalchemy.exc import DBAPIError

from core.repositories.errors import LoadNotFound
from core.repositories.feeds import FeedRepository
from core.repositories.tables import ProposalLogEntry, RunEventRow
from core.steps.dependencies import gate, retry_waits, set_dependencies
from core.steps.run_timeline import timeline_of
from ports.config import Settings
from tests.configured import certified_load, go_live
from tests.conftest import dev_user_for, running_app
from tests.onboarded import registered_feed
from tests.test_sla_check import check, live_feed
from tests.test_sla_teams import IMPACT, body, row, save, team

NOW = datetime(2026, 11, 2, 7, 0, tzinfo=UTC)  # a Monday: B's business date (daily 06:30 UTC) is NOW.date()
STAGES = ("raw", "curated", "validated", "standard")


def kinds(timeline) -> list[str]:
    return [e.event for e in timeline.events]


def feed(session, code: str):
    f = FeedRepository(session).create_candidate(code=code, name=code)
    registered_feed(session, f.id)
    return f.id


def test_a_released_load_has_its_timeline_oldest_first(db_session):
    f, _ = live_feed(db_session, "syn_tl_released")
    load = certified_load(db_session, f, "released", received_at=datetime.now(UTC) - timedelta(hours=1))
    before = db_session.scalar(select(func.count()).select_from(ProposalLogEntry))
    shown = timeline_of(db_session, load.id)
    assert shown.outcome == "timeline_shown" and shown.feed_code == "syn_tl_released"
    stages = [k for s in STAGES for k in ("stage_started", "stage_ended")]
    assert kinds(shown) == ["file_arrived", "arrival_checked", "load_started", *stages, "certified"]
    ats = [e.at for e in shown.events]
    assert ats == sorted(ats)
    assert [e.detail.get("stage") for e in shown.events if e.event.startswith("stage_")] == [s for s in STAGES for _ in (1, 2)]
    certified = shown.events[-1]
    assert certified.detail["outcome"] == "released" and certified.detail["trust_score"] == 100.0
    assert "released" in certified.words and "trust 100.0" in certified.words
    assert shown.events[1].detail == {"outcome": "on_time_complete"}
    assert shown.not_recorded == []
    assert db_session.scalar(select(func.count()).select_from(ProposalLogEntry)) == before  # no model call


def test_a_held_load_shows_its_breach_and_each_level_sent(db_session):
    desk = team(db_session, "Timeline desk", users=("dev-exceptions",), on_call="+44 7700 900120")
    head = team(db_session, "Timeline head", users=("dev-operator",))
    f, _ = live_feed(db_session, "syn_tl_held")
    save(db_session, f, body(("exceptions_over_tolerance", None, [row(1, 0, desk.team_id),
                                                                    row(2, 30, head.team_id, impact=IMPACT)])))
    load = certified_load(db_session, f, "held")
    at = datetime.now(UTC) + timedelta(minutes=1)
    assert check(db_session, f, at).sent == 1
    assert check(db_session, f, at + timedelta(minutes=31)).sent == 1
    shown = timeline_of(db_session, load.id)
    assert kinds(shown)[-4:] == ["certified", "breach_opened", "level_sent", "level_sent"]
    certified, opened, first, second = shown.events[-4:]
    assert certified.detail["outcome"] == "held_consumers_warned" and certified.detail["trust_score"] == 50.0
    assert opened.at == at and opened.detail["event"] == "exceptions_over_tolerance"
    assert "Exceptions over tolerance" in opened.words
    assert (first.at, first.detail["level"], first.detail["teams"]) == (at, 1, ["Timeline desk"])
    assert (second.at, second.detail["level"], second.detail["teams"]) == (at + timedelta(minutes=31), 2, ["Timeline head"])
    assert "level 2" in second.words and "Timeline head" in second.words


def test_a_due_breach_closed_by_the_load_is_on_its_timeline(db_session):
    from tests.test_sla_check import GRACE, NOW as SLA_NOW, next_due

    desk = team(db_session, "Due desk")
    f, _ = live_feed(db_session, "syn_tl_due", live_at=SLA_NOW)
    save(db_session, f, body(("waiting_for_file", None, [row(1, 0, desk.team_id)])))
    due = next_due()
    assert check(db_session, f, due + GRACE).opened == 1
    load = certified_load(db_session, f, "released", received_at=due + GRACE + timedelta(minutes=10))
    check(db_session, f, due + GRACE + timedelta(minutes=15))
    shown = timeline_of(db_session, load.id)
    assert kinds(shown)[:3] == ["breach_opened", "level_sent", "file_arrived"]
    assert "breach_closed" in kinds(shown)
    closed = next(e for e in shown.events if e.event == "breach_closed")
    assert closed.at == due + GRACE + timedelta(minutes=15) and closed.detail["event"] == "waiting_for_file"


def test_each_dependent_feed_is_told_once_on_the_released_load(db_session):
    a, b, c = feed(db_session, "syn_tl_dep_a"), feed(db_session, "syn_tl_dep_b"), feed(db_session, "syn_tl_dep_c")
    for f in (b, c):
        go_live(db_session, f)
        set_dependencies(db_session, feed_id=f, depends_on=[a], user=dev_user_for("backend_team"))
    assert gate(db_session, feed_id=c, now=NOW - timedelta(minutes=20), by="daily job") is not None  # c waits
    load = certified_load(db_session, a, "released", received_at=NOW - timedelta(minutes=30))
    assert gate(db_session, feed_id=b, now=NOW, by="daily job") is None  # b's load starts at once
    assert gate(db_session, feed_id=b, now=NOW + timedelta(minutes=5), by="Load now") is None  # told once
    db_session.commit()  # the re-try rolls back its first session (the fixture's commit is a savepoint)
    retried = retry_waits(lambda: _same(db_session), now=NOW + timedelta(minutes=10), load=None)
    assert retried.resumed == 1
    told = [e for e in timeline_of(db_session, load.id).events if e.event == "dependent_told"]
    assert [(e.at, e.detail["code"], e.detail["how"]) for e in told] == [
        (NOW, "syn_tl_dep_b", "load_started"), (NOW + timedelta(minutes=10), "syn_tl_dep_c", "wait_closed")]
    assert all(e.detail["business_date"] == NOW.date().isoformat() for e in told)
    assert "syn_tl_dep_b" in told[0].words


def _same(session):
    from contextlib import nullcontext

    return nullcontext(session)


def test_every_event_carries_its_time(db_session):
    f, _ = live_feed(db_session, "syn_tl_times")
    for status in ("released", "held"):
        load = certified_load(db_session, f, status)
        for e in timeline_of(db_session, load.id).events:
            assert e.at is not None and e.at.tzinfo is not None, e
            assert e.words


def test_a_load_from_before_this_phase_says_what_was_not_recorded(db_session, monkeypatch):
    from core.repositories import run_events

    f, _ = live_feed(db_session, "syn_tl_old")
    monkeypatch.setattr(run_events.RunEventRepository, "add", lambda self, **kw: None)  # the code before 7.40 wrote none
    load = certified_load(db_session, f, "released")
    monkeypatch.undo()
    shown = timeline_of(db_session, load.id)
    assert "arrival_checked" not in kinds(shown) and kinds(shown)[0] == "file_arrived" and kinds(shown)[-1] == "certified"
    assert shown.not_recorded == ["arrival checked", "dependent feeds told"]
    assert shown.note == "Not recorded before phase 7.40: arrival checked, dependent feeds told."


def test_an_unknown_load_is_load_not_found(db_session):
    with pytest.raises(LoadNotFound):
        timeline_of(db_session, uuid4())


def test_the_guard_refuses_a_run_event_of_another_feed_and_any_change(db_session):
    f, _ = live_feed(db_session, "syn_tl_guard")
    other, _ = live_feed(db_session, "syn_tl_guard_other")
    load = certified_load(db_session, f, "released")
    with pytest.raises(DBAPIError, match="not a load of feed"):
        with db_session.begin_nested():
            db_session.execute(text("INSERT INTO run_events (feed_id, load_id, event, at, detail) "
                                    "VALUES (:f, :l, 'dependent_told', now(), '{\"feed_id\": \"x\"}')"),
                               {"f": other, "l": load.id})
    with pytest.raises(DBAPIError, match="append-only"):
        with db_session.begin_nested():
            db_session.execute(text("UPDATE run_events SET at = now() WHERE load_id = :l"), {"l": load.id})
    with pytest.raises(DBAPIError, match="uq_run_events_one_arrival_check"):
        with db_session.begin_nested():
            db_session.execute(text("INSERT INTO run_events (feed_id, load_id, event, at, detail) "
                                    "VALUES (:f, :l, 'arrival_checked', now(), '{\"outcome\": \"on_time_complete\"}')"),
                               {"f": f, "l": load.id})
    assert db_session.scalar(select(func.count()).select_from(RunEventRow).where(RunEventRow.load_id == load.id)) == 1


@pytest.mark.anyio
async def test_the_api_answers_the_timeline_and_404_for_an_unknown_load(db_session, migrated_engine):
    f, _ = live_feed(db_session, "syn_tl_api")
    load = certified_load(db_session, f, "released")
    async with running_app(engine=migrated_engine, settings=Settings(_env_file=None), session=db_session) as client:
        got = await client.get(f"/api/amaze/loads/{load.id}/timeline", headers={"X-Dev-User": "dev-data-steward"})
        assert got.status_code == 200, got.text
        assert got.json()["events"][0]["event"] == "file_arrived"
        missing = await client.get(f"/api/amaze/loads/{uuid4()}/timeline", headers={"X-Dev-User": "dev-data-steward"})
        assert missing.status_code == 404
