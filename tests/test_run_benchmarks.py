"""Phase 7.40, T2 (plan docs/plans/phase-7.40.md, assumptions 10 to 12): per feed, over its last 30 scheduled loads, the arrival
delay against the expected time, the load duration (first stage started to certified) and end to end (expected to certified):
average, 90th percentile (nearest rank), slowest and latest, and the load-duration series for the chart. Read only, computed
by code; no new table; no model call. Times are injected."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from sqlalchemy import func, select

from core.repositories.errors import FeedNotFound
from core.repositories.tables import ProposalLogEntry
from core.steps.run_benchmarks import FEWER_THAN_TWO, RunTimes, benchmarks, runs_of
from ports.config import Settings
from tests.configured import certified_load
from tests.conftest import running_app
from tests.test_sla_check import GRACE, NOW, live_feed, next_due

T0 = datetime(2026, 11, 2, 6, 30, tzinfo=UTC)


def run(day: int, *, late: float | None, load: float | None, expected: bool = True) -> RunTimes:
    """A run on day `day`: expected at 06:30, received `late` minutes after it, loaded in `load` minutes after a 1 minute
    start (None: not certified)."""
    due = T0 + timedelta(days=day)
    received = due + timedelta(minutes=late or 0)
    started = received + timedelta(minutes=1)
    return RunTimes(load_id=uuid4(), received_at=received, status="released" if load is not None else "failed_rolled_back",
                    expected_at=due if expected else None, started_at=started,
                    certified_at=started + timedelta(minutes=load) if load is not None else None)


def test_the_figures_for_a_fixed_set_of_loads():
    runs = [run(0, late=0, load=10), run(1, late=5, load=20), run(2, late=-3, load=12), run(3, late=30, load=None),
            run(4, late=2, load=8, expected=False)]
    shown = benchmarks(runs)
    by = {m.measure: m for m in shown.measures}
    delay = by["arrival_delay"]
    assert (delay.count, delay.average, delay.p90) == (4, 8.0, 30.0)  # 0, 5, -3, 30 (the unexpected load has none)
    assert (delay.slowest.minutes, delay.slowest.load_id) == (30.0, runs[3].load_id)
    assert (delay.latest.minutes, delay.latest.load_id) == (30.0, runs[3].load_id)
    load = by["load_duration"]
    assert (load.count, load.average, load.p90, load.slowest.minutes, load.latest.minutes) == (4, 12.5, 20.0, 20.0, 8.0)
    assert load.slowest.load_id == runs[1].load_id and load.latest.load_id == runs[4].load_id
    end = by["end_to_end"]  # expected to certified: 11, 26, 10; the failed and the unexpected loads have none
    assert (end.count, end.average, end.p90, end.slowest.minutes, end.latest.minutes) == (3, 15.7, 26.0, 26.0, 10.0)
    assert all(m.note is None for m in shown.measures)
    assert [p.minutes for p in shown.chart] == [10.0, 20.0, 12.0, 8.0]  # load duration, oldest first
    assert [r.load_minutes for r in shown.runs] == [10.0, 20.0, 12.0, None, 8.0]


def test_the_90th_percentile_is_the_nearest_rank():
    runs = [run(d, late=d, load=float(d + 1)) for d in range(10)]  # load durations 1 to 10
    load = {m.measure: m for m in benchmarks(runs).measures}["load_duration"]
    assert (load.p90, load.average) == (9.0, 5.5)  # the 9th of 10 (ceil(0.9 * 10))
    assert {m.measure: m for m in benchmarks(runs[:9]).measures}["load_duration"].p90 == 9.0  # ceil(8.1) = the 9th of 9


def test_fewer_than_two_loads_says_so_instead_of_a_figure():
    for runs in ([], [run(0, late=4, load=10)]):
        shown = benchmarks(runs)
        for m in shown.measures:
            assert m.note == FEWER_THAN_TWO == "Fewer than 2 loads: no figure yet."
            assert (m.average, m.p90, m.slowest, m.latest) == (None, None, None, None)
        assert shown.chart == []
    two = benchmarks([run(0, late=4, load=None), run(1, late=6, load=10)])  # two delays but one duration
    by = {m.measure: m for m in two.measures}
    assert by["arrival_delay"].note is None and by["arrival_delay"].average == 5.0
    assert by["load_duration"].note == FEWER_THAN_TWO and two.chart == []


def test_a_feed_s_runs_read_from_its_loads_and_deliveries(db_session):
    feed, _ = live_feed(db_session, "syn_runs_db", live_at=NOW)
    due = next_due()
    loads = [certified_load(db_session, feed, status, received_at=due + timedelta(days=d, minutes=m))
             for d, m, status in ((0, 10, "released"), (1, -5, "held"))]
    before = db_session.scalar(select(func.count()).select_from(ProposalLogEntry))
    shown = runs_of(db_session, feed, now=due + timedelta(days=1, minutes=10) + GRACE)
    assert shown.outcome == "runs_shown" and shown.last == 30
    assert [r.load_id for r in shown.runs] == [x.id for x in loads]  # oldest first
    assert [r.expected_at for r in shown.runs] == [due, due + timedelta(days=1)]
    assert [r.arrival_delay_minutes for r in shown.runs] == [10.0, -5.0]
    assert all(r.load_minutes is not None and r.load_minutes >= 0 for r in shown.runs)  # held is certified too
    assert {m.measure: m for m in shown.measures}["arrival_delay"].average == 2.5
    assert db_session.scalar(select(func.count()).select_from(ProposalLogEntry)) == before  # no model call


def test_an_unknown_feed_is_feed_not_found(db_session):
    with pytest.raises(FeedNotFound):
        runs_of(db_session, uuid4(), now=NOW)


@pytest.mark.anyio
async def test_the_api_answers_a_feed_s_runs_and_404_for_an_unknown_feed(db_session, migrated_engine):
    feed, _ = live_feed(db_session, "syn_runs_api")
    certified_load(db_session, feed, "released")
    async with running_app(engine=migrated_engine, settings=Settings(_env_file=None), session=db_session) as client:
        got = await client.get(f"/api/amaze/feeds/{feed}/runs", headers={"X-Dev-User": "dev-operator"})
        assert got.status_code == 200, got.text
        assert len(got.json()["runs"]) == 1 and got.json()["measures"][0]["note"] == "Fewer than 2 loads: no figure yet."
        missing = await client.get(f"/api/amaze/feeds/{uuid4()}/runs", headers={"X-Dev-User": "dev-operator"})
        assert missing.status_code == 404
